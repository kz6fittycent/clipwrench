"""What a media file contains, from ffprobe."""

import hashlib
import json
import subprocess
from dataclasses import asdict, dataclass
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from typing import Any, Literal

from clipwrench.core.errors import UserError

_STANDARD_RATES = [Fraction(n, d) for n, d in
                   ((24000, 1001), (24, 1), (25, 1), (30000, 1001), (30, 1), (48, 1), (50, 1),
                    (60000, 1001), (60, 1), (100, 1), (120, 1))]  # fmt: skip
_HDR: dict[str, Literal["HLG", "PQ"]] = {"smpte2084": "PQ", "arib-std-b67": "HLG"}


@dataclass(frozen=True)
class MediaInfo:
    duration_us: int
    video_codec: str | None
    width: int  # as displayed, after rotation
    height: int
    rate: Fraction | None  # the rate the camera aimed for
    average_rate: Fraction | None
    variable_rate: bool
    rotation: int
    hdr: Literal["HLG", "PQ"] | None
    audio_codec: str | None
    channels: int
    channel_layout: str
    sample_rate: int

    def to_json(self) -> str:
        data = asdict(self)
        return json.dumps({k: str(v) if isinstance(v, Fraction) else v for k, v in data.items()})

    @classmethod
    def from_json(cls, text: str) -> "MediaInfo":
        data = json.loads(text)
        for key in ("rate", "average_rate"):
            data[key] = Fraction(data[key]) if data[key] else None
        return cls(**data)


def _ffprobe(path: Path, *args: str) -> dict[str, Any]:
    done = subprocess.run(  # noqa: S603
        ["ffprobe", "-v", "error", *args, "-of", "json", "-i", str(path.absolute())],  # noqa: S607
        capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120, check=False,
    )  # fmt: skip
    if done.returncode != 0:
        raise UserError(
            f"{path.name} can't be read as video or audio.",
            "Check that the file is complete and plays elsewhere.",
        )
    result: dict[str, Any] = json.loads(done.stdout)
    return result


def _fraction(text: str | None) -> Fraction | None:
    top, _, bottom = (text or "0/0").partition("/")
    return Fraction(int(top), int(bottom)) if int(top) and int(bottom or 1) else None


def _aimed_rate(nominal: Fraction | None, average: Fraction | None) -> Fraction | None:
    """Phones report averages like 60.008. Take the standard rate they meant."""
    target = average or nominal
    if target is None:
        return None
    closest = min(_STANDARD_RATES, key=lambda rate: abs(rate - target))
    if nominal in _STANDARD_RATES and nominal and abs(nominal - target) / target < Fraction(1, 200):
        return nominal
    return closest


def _uneven(path: Path) -> bool:
    """Look at the first frames' real spacing: averages hide a variable rate."""
    data = _ffprobe(path, "-select_streams", "v:0", "-read_intervals", "%+#600",
                    "-show_entries", "packet=pts_time")  # fmt: skip
    times = sorted(float(p["pts_time"]) for p in data.get("packets", []) if "pts_time" in p)
    gaps = sorted(b - a for a, b in pairwise(times))
    if len(gaps) < 3:
        return False
    middle = gaps[len(gaps) // 2]
    return sum(abs(gap - middle) > middle * 0.25 for gap in gaps) > len(gaps) * 0.02


def probe(path: Path) -> MediaInfo:
    data = _ffprobe(path, "-show_format", "-show_streams")
    streams = data.get("streams", [])
    pictures = [s for s in streams if s["codec_type"] == "video"
                and not s.get("disposition", {}).get("attached_pic")]  # fmt: skip
    sounds = [s for s in streams if s["codec_type"] == "audio" and int(s.get("channels", 0))]
    if not pictures and not sounds:
        raise UserError(f"{path.name} has no video or audio.", "Remove it or pick another file.")
    video: dict[str, Any] = pictures[0] if pictures else {}
    audio: dict[str, Any] = sounds[0] if sounds else {}
    main = video or audio
    container = data["format"]
    seconds = Fraction(main.get("duration") or container.get("duration") or 0)
    if main.get("duration"):  # count from the file's origin, as ffmpeg's -ss does
        start = Fraction(main.get("start_time") or 0)
        seconds += max(start - Fraction(container.get("start_time") or 0), Fraction(0))
    if seconds <= 0:
        raise UserError(f"{path.name} reports no length.", "Re-save or remux the file.")
    rotation = next((int(d["rotation"]) for d in video.get("side_data_list", [])
                     if "rotation" in d), 0) % 360  # fmt: skip
    width, height = int(video.get("width", 0)), int(video.get("height", 0))
    if rotation in (90, 270):
        width, height = height, width
    average = _fraction(video.get("avg_frame_rate"))
    return MediaInfo(
        duration_us=round(seconds * 1_000_000),
        video_codec=video.get("codec_name"),
        width=width,
        height=height,
        rate=_aimed_rate(_fraction(video.get("r_frame_rate")), average),
        average_rate=average,
        variable_rate=bool(video) and _uneven(path),
        rotation=rotation,
        hdr=_HDR.get(video.get("color_transfer", "")),
        audio_codec=audio.get("codec_name"),
        channels=int(audio.get("channels", 0)),
        channel_layout=audio.get("channel_layout", ""),
        sample_rate=int(audio.get("sample_rate", 0)),
    )


def fingerprint(path: Path) -> str:
    """Identifies content without reading gigabytes: size, time, first and last megabyte."""
    stat = path.stat()
    digest = hashlib.sha256(f"{stat.st_size}:{stat.st_mtime_ns}".encode())
    with path.open("rb") as file:
        digest.update(file.read(1 << 20))
        file.seek(max(stat.st_size - (1 << 20), 0))
        digest.update(file.read(1 << 20))
    return digest.hexdigest()[:24]
