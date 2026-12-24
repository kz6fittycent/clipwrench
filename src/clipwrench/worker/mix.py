"""The final mix, computed on samples so that levels are exact and can be checked."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from clipwrench.core.timeline import Format, Music
from clipwrench.worker.process import run_ffmpeg

Stereo = np.ndarray[Any, np.dtype[np.float32]]
STEP_S = 0.02
ATTACK_S, RELEASE_S = 0.3, 0.8
MAX_BOOST_DB = 18.0  # beyond this the background noise becomes the problem


def raw_input(path: Path, rate: int) -> tuple[str, ...]:
    return ("-f", "f32le", "-ar", str(rate), "-ac", "2", "-i", str(path))


def measure(
    source: Sequence[str], log: Path, cwd: Path, first: str = "anull"
) -> dict[str, float | None]:
    """Loudness in stereo, as it will be delivered: a mono mix reads about 3 dB lower."""
    said = run_ffmpeg(
        ("ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-v", "info", *source, "-map", "0:a:0",
         "-af", f"{first},aformat=channel_layouts=stereo,ebur128=peak=true:framelog=quiet",
         "-f", "null", "-"), log, cwd,
    )  # fmt: skip
    summary = "\n".join(said).rpartition("Summary:")[2]

    def value(label: str) -> float | None:
        found = re.search(rf"^\s*{label}:\s*(-?[\d.]+)", summary, re.MULTILINE)
        return float(found[1]) if found else None

    loud = value("I")
    return {"integrated_lufs": None if loud is None or loud <= -69 else loud,
            "loudness_range_lu": value("LRA"), "true_peak_dbtp": value("Peak")}  # fmt: skip


def _open(path: Path) -> Stereo:
    if path.stat().st_size == 0:
        return np.zeros((0, 2), np.float32)
    return np.memmap(path, np.float32, "r").reshape(-1, 2)


def _power(db: np.ndarray[Any, Any]) -> float:
    return float(10 * np.log10(np.mean(10 ** (db / 10))))


def step_levels(sound: Stereo, rate: int) -> np.ndarray[Any, np.dtype[np.float64]]:
    """Level in dB for every 20 ms."""
    hop = round(rate * STEP_S)
    count = len(sound) // hop
    levels = np.empty(count)
    for at in range(0, count, 3000):
        part = np.asarray(sound[at * hop : min(at + 3000, count) * hop], np.float64)
        levels[at : at + 3000] = (part.reshape(-1, hop, 2) ** 2).mean((1, 2))
    return 10 * np.log10(levels + 1e-12)


def speaking(levels: np.ndarray[Any, Any]) -> np.ndarray[Any, np.dtype[np.bool_]]:
    """Where someone speaks: clearly above this recording's own background."""
    audible = levels[levels > -65]
    if len(audible) < 5:
        return np.zeros(len(levels), bool)
    floor, loud = np.percentile(audible, 10), np.percentile(audible, 95)
    limit = floor + 0.4 * (loud - floor) if loud - floor > 8 else loud - 12
    return levels > max(limit, -50)


def _duck_curve(active: np.ndarray[Any, Any], depth_db: float) -> np.ndarray[Any, Any]:
    """Gain in dB per step: down before speech starts, back up slowly after it."""
    held = active.copy()
    hold = round(RELEASE_S / STEP_S)
    for shift in range(1, hold):  # short pauses must not pump the music
        held[shift:] |= active[:-shift]
    wanted = np.where(held, -depth_db, 0.0)
    down, up = depth_db * STEP_S / ATTACK_S, depth_db * STEP_S / RELEASE_S
    result = wanted.copy()
    for i in range(1, len(result)):
        result[i] = min(result[i], result[i - 1] + up)
    for i in range(len(result) - 2, -1, -1):  # start going down early, to arrive in time
        result[i] = min(result[i], result[i + 1] + down)
    return result


@dataclass(frozen=True)
class Track:
    music: Music
    path: Path
    lufs: float | None  # of the whole piece, at gain 0


def mix(speech: Path, speech_lufs: float | None, tracks: list[Track], fmt: Format,
        target: float | None, out: Path) -> dict[str, Any]:  # fmt: skip
    """Write speech plus music to one file. Returns the gains used and the balance reached."""
    rate = fmt.audio_rate
    voice = _open(speech)
    gain_db = 0.0
    if target is not None and speech_lufs is not None:
        gain_db = min(target - speech_lufs, MAX_BOOST_DB)
    levels = step_levels(voice, rate) + gain_db
    active = speaking(levels)
    hop = round(rate * STEP_S)
    edges = np.arange(len(levels)) * hop

    beds = []
    report = []
    for track in tracks:
        item, sound = track.music, _open(track.path)
        level = 0.0
        if target is not None and track.lufs is not None:
            level = target - track.lufs  # so gain_db means "relative to the speech"
        level += item.gain_db
        curve = (_duck_curve(active, item.duck_db) if item.duck_db and len(active)
                 else np.zeros(max(len(levels), 1)))  # fmt: skip
        first = fmt.sample_at(item.start)
        beds.append((sound, first, level, curve))
        quiet = step_levels(sound, rate) + level
        a = round(first / hop)
        n = min(len(quiet), len(levels) - a)
        both = active[a : a + n] & (quiet[:n] > -70)
        under = None
        if both.sum() > 10:
            under = round(float(_power(levels[a : a + n][both])
                                - _power((quiet[:n] + curve[a : a + n])[both])), 1)  # fmt: skip
        report.append({"id": item.id, "db_under_speech": under})

    with out.open("wb") as file:
        size = rate * 10
        for at in range(0, len(voice), size):
            block = np.asarray(voice[at : at + size], np.float32) * np.float32(10 ** (gain_db / 20))
            for sound, first, level, curve in beds:
                a, b = max(at, first), min(at + len(block), first + len(sound))
                if a >= b:
                    continue
                points = np.arange(a, b)
                gain = 10 ** ((level + np.interp(points, edges, curve)) / 20) if len(edges) else 1.0
                piece = np.asarray(sound[a - first : b - first])
                block[a - at : b - at] += (piece * np.reshape(gain, (-1, 1))).astype(np.float32)
            file.write(block.astype(np.float32).tobytes())
    return {
        "speech_gain_db": round(gain_db, 1),
        "speech_seconds": round(active.sum() * STEP_S, 1),
        "music": report,
        "expected_lufs": None if target is None or speech_lufs is None else speech_lufs + gain_db,
    }
