"""Loudness, levels and tempo."""

import os
import re
from pathlib import Path
from typing import Any

import numpy as np

from clipwrench.core.analysis import STEP
from clipwrench.core.errors import UserError
from clipwrench.worker.process import FfmpegError, run_ffmpeg

SPEECH_RATE = 16000
Samples = np.ndarray[Any, np.dtype[np.float32]]


def load_mono(source: Path, work: Path, log: Path, rate: int = SPEECH_RATE,
              start: float = 0, seconds: float | None = None) -> Samples:  # fmt: skip
    """Decode with our ffmpeg, starting from the file's own time zero."""
    raw = work / f"part-mono-{os.getpid()}.f32"
    length = ("-t", str(seconds)) if seconds else ()
    try:
        run_ffmpeg(("ffmpeg", "-nostdin", "-y", "-v", "error", "-ss", str(start), *length,
                    "-i", str(source), "-map", "0:a:0", "-af",
                    f"aresample={rate}:async=1:first_pts=0", "-ac", "1", "-f", "f32le", raw.name),
                   log, work)  # fmt: skip
        return np.fromfile(raw, np.float32)
    except FfmpegError as exc:
        raise UserError(f"The sound of {source.name} can't be read ({exc.reason}).",
                        "Try re-saving the file.", log=str(log)) from exc  # fmt: skip
    finally:
        raw.unlink(missing_ok=True)


def save_levels(audio: Samples, path: Path) -> None:
    hop = round(SPEECH_RATE * STEP)
    count = len(audio) // hop
    power = (audio[: count * hop].reshape(count, hop) ** 2).mean(1)
    smooth = np.convolve(power, np.ones(4) / 4, "same")
    db = np.maximum(10 * np.log10(smooth + 1e-10), -90)
    part = path.with_name(f"part-{os.getpid()}-{path.name}")
    np.save(part, (db * 100).astype(np.int16), allow_pickle=False)
    part.replace(path)


def loudness(source: Path, work: Path, log: Path) -> dict[str, float | None]:
    """Measured in stereo, as it will be delivered: a mono mix reads about 3 dB lower."""
    said = run_ffmpeg(
        ("ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-v", "info", "-i", str(source),
         "-map", "0:a:0", "-af", "aformat=channel_layouts=stereo,ebur128=peak=true:framelog=quiet",
         "-f", "null", "-"), log, work,
    )  # fmt: skip
    summary = "\n".join(said).rpartition("Summary:")[2]

    def value(label: str) -> float | None:
        found = re.search(rf"^\s*{label}:\s*(-?[\d.]+)", summary, re.MULTILINE)
        return float(found[1]) if found else None

    return {"integrated_lufs": value("I"), "loudness_range_lu": value("LRA"),
            "true_peak_dbtp": value("Peak")}  # fmt: skip


def tempo(audio: Samples) -> tuple[float | None, float]:
    """Beats per minute and a 0-1 confidence, from how the onsets repeat."""
    size, hop = 1024, 160  # 10 ms at 16 kHz
    audio = audio[: SPEECH_RATE * 120]
    if len(audio) < SPEECH_RATE * 8:
        return None, 0.0
    frames = np.lib.stride_tricks.sliding_window_view(audio, size)[::hop] * np.hanning(size)
    spectrum = np.log1p(100 * np.abs(np.fft.rfft(frames, axis=1)))
    onsets = np.maximum(np.diff(spectrum, axis=0), 0).sum(1)
    onsets = onsets - np.convolve(onsets, np.ones(100) / 100, "same")
    size2 = 2 * len(onsets)
    power = np.abs(np.fft.rfft(onsets, size2)) ** 2
    repeat = np.fft.irfft(power)[: len(onsets)]
    if repeat[0] <= 0:
        return None, 0.0
    repeat = repeat / repeat[0]
    lags = np.arange(30, 101)  # 200 down to 60 BPM
    bpm = 6000 / lags
    # Several beats must line up too, and people hear tempo near 120 more readily.
    score = sum(np.interp(lags * k, np.arange(len(repeat)), repeat) / k for k in (1, 2, 4))
    score = score * np.exp(-0.5 * (np.log2(bpm / 120) / 0.9) ** 2)
    best = int(score.argmax())
    lag = float(lags[best])
    if 0 < best < len(lags) - 1:
        a, b, c = score[best - 1 : best + 2]
        lag += float(0.5 * (a - c) / (a - 2 * b + c))
    return round(6000 / lag, 1), round(float(np.clip(repeat[lags[best]], 0, 1)), 2)
