"""Stills for the model to look at: single frames and contact sheets."""

import os
import subprocess
import tempfile
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from clipwrench.core.errors import UserError

FONT_PLACES = (
    Path(os.environ.get("SNAP", "/")) / "usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
)
SHEET_COLUMNS = 5
CELL_WIDTH = 304  # five across stays inside the size models see without shrinking
VIEW_SIZE = 1536


@dataclass(frozen=True)
class Shot:
    path: Path
    frame: int  # at the project rate
    label: str = ""


def _font() -> Path:
    for place in FONT_PLACES:
        if place.is_file():
            return place
    raise UserError("The label font is missing.", "Reinstall the app, or install fonts-dejavu.")


def _run(args: Sequence[str], cwd: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(  # noqa: S603
        ["ffmpeg", "-nostdin", "-y", "-v", "error", *args],  # noqa: S607
        cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=False,
    )  # fmt: skip


def _grab(shot: Shot, rate: Fraction, scale: str, folder: str, name: str) -> None:
    """The same half-frame-early seek as the renderer, so both show the same picture."""
    at = max(shot.frame / rate - 1 / (2 * rate), Fraction(0))
    filters = [scale]
    if shot.label:
        # Text goes through a file, never through filter syntax.
        Path(folder, f"{name}.txt").write_text(shot.label, encoding="utf-8")
        filters.append(f"drawtext=fontfile=font.ttf:textfile={name}.txt:expansion=none:"
                       "fontsize=17:fontcolor=white:box=1:boxcolor=black@0.7:boxborderw=4:"
                       "x=4:y=h-th-6")  # fmt: skip
    done = _run(("-ss", f"{float(at):.6f}", "-i", str(shot.path.absolute()), "-map", "0:v:0",
                 "-frames:v", "1", "-vf", ",".join(filters), "-q:v", "3", f"{name}.jpg"),
                folder)  # fmt: skip
    if done.returncode != 0 or not Path(folder, f"{name}.jpg").exists():
        raise UserError(f"No picture could be read at frame {shot.frame} of {shot.path.name}.",
                        "Try a slightly earlier frame.")  # fmt: skip


def _grab_all(shots: Sequence[Shot], rate: Fraction, scale: str, folder: str) -> list[str]:
    Path(folder, "font.ttf").symlink_to(_font())
    names = [f"shot{number:03}" for number in range(len(shots))]
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(lambda pair: _grab(pair[0], rate, scale, folder, pair[1]),
                      zip(shots, names, strict=True)))  # fmt: skip
    return names


def frames(shots: Sequence[Shot], rate: Fraction, full_size: bool = False) -> list[bytes]:
    limit = f"min({VIEW_SIZE}\\,iw)"
    tall = f"min({VIEW_SIZE}\\,ih)"
    scale = "null" if full_size else (
        f"scale=w={limit}:h={tall}:force_original_aspect_ratio=decrease")  # fmt: skip
    with tempfile.TemporaryDirectory() as folder:
        names = _grab_all(shots, rate, scale, folder)
        return [Path(folder, f"{name}.jpg").read_bytes() for name in names]


def contact_sheet(shots: Sequence[Shot], rate: Fraction, shape: tuple[int, int]) -> bytes:
    """One picture holding every shot, each with its time and frame burned in."""
    height = round(CELL_WIDTH * shape[1] / shape[0] / 2) * 2
    scale = (f"scale={CELL_WIDTH}:{height}:force_original_aspect_ratio=decrease,"
             f"pad={CELL_WIDTH}:{height}:-1:-1")  # fmt: skip
    columns = min(SHEET_COLUMNS, len(shots))
    rows = -(-len(shots) // columns)
    with tempfile.TemporaryDirectory() as folder:
        _grab_all(shots, rate, scale, folder)
        done = _run(("-i", "shot%03d.jpg", "-frames:v", "1", "-vf",
                     f"tile={columns}x{rows}:padding=4:color=black", "-q:v", "4", "sheet.jpg"),
                    folder)  # fmt: skip
        if done.returncode != 0:
            raise UserError("The contact sheet could not be put together.", "Ask for fewer frames.")
        return Path(folder, "sheet.jpg").read_bytes()
