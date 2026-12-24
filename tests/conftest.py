"""Synthetic footage that knows its own frame numbers.

Each picture carries its source frame number as 16 black or white columns, and the sound has a
click exactly where every 30th frame starts. So a render can be checked frame by frame.
"""

import fcntl
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest

RATE = 48000
W, H = 640, 360
BITS = 16


def ffmpeg(*args: str) -> bytes:
    command = ["ffmpeg", "-nostdin", "-v", "error", "-y", *args]
    done = subprocess.run(command, check=True, capture_output=True, stdin=subprocess.DEVNULL)
    return done.stdout


def make_footage(path: Path, frames: int, fps: float = 60, retime: float | None = None) -> Path:
    """`retime` spaces frames for another average rate on a coarse phone-style 1/600 s clock."""
    real = retime or fps
    sound = np.zeros((round(frames / real * RATE), 2), np.float32)
    for frame in range(0, frames, 30):
        at = round(frame / real * RATE)
        sound[at : at + 96] = 0.8
    raw = path.with_suffix(".f32")
    raw.write_bytes(sound.tobytes())
    code = f"if(bitand(N\\,pow(2\\,floor(X*{BITS}/W)))\\,225\\,25)"
    timing = f",settb=1/600,setpts=round(N/{retime}*600)" if retime else ""
    clock = ["-fps_mode", "passthrough", "-video_track_timescale", "600"] if retime else []
    picture = f"color=gray:s={W}x{H}:r={fps},format=gray,geq=lum='{code}'{timing}"
    ffmpeg("-f", "lavfi", "-i", picture,
           "-f", "f32le", "-ar", str(RATE), "-ac", "2", "-i", str(raw), "-frames:v", str(frames),
           "-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", "-g", "45",
           "-pix_fmt", "yuv420p", *clock, "-c:a", "pcm_s16le", str(path))  # fmt: skip
    raw.unlink()
    return path


def read_numbers(path: Path, width: int = W, height: int = H) -> list[int]:
    """The source frame number shown in every frame of a file, by decoding all of it."""
    raw = np.frombuffer(ffmpeg("-i", str(path), "-map", "0:v:0", "-fps_mode", "passthrough",
                               "-vf", f"crop={width}:2:0:{height // 2},format=gray",
                               "-f", "rawvideo", "-"), np.uint8)  # fmt: skip
    rows = raw.reshape(-1, 2, width)[:, 0]
    step = width // BITS
    bits = rows[:, step // 2 :: step][:, :BITS] > 125
    return [int(n) for n in bits @ (1 << np.arange(BITS))]


def read_sound(path: Path) -> np.ndarray:
    raw = ffmpeg("-i", str(path), "-map", "0:a:0", "-f", "f32le", "-ar", str(RATE), "-ac", "2", "-")
    return np.frombuffer(raw, np.float32).reshape(-1, 2)


def click_times(sound: np.ndarray) -> list[float]:
    loud = np.flatnonzero(np.abs(sound[:, 0]) > 0.3)
    starts = loud[np.insert(np.diff(loud) > RATE // 100, 0, True)] if len(loud) else loud
    return [float(s) / RATE for s in starts]


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Every test gets its own media folder and job database."""
    monkeypatch.setenv("CLIPWRENCH_MEDIA", str(tmp_path / "media"))
    monkeypatch.setenv("SNAP_USER_COMMON", str(tmp_path / "common"))
    return tmp_path


@pytest.fixture(scope="session")
def footage(tmp_path_factory: pytest.TempPathFactory, worker_id: str) -> dict[str, Path]:
    """Made once per run, whichever test process gets there first."""
    base = tmp_path_factory.getbasetemp()
    folder = (base if worker_id == "master" else base.parent) / "footage"
    folder.mkdir(exist_ok=True)
    files = {"exact": folder / "exact.mov", "phone": folder / "phone.mov"}
    with (folder / "lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not (folder / "ready").exists():
            with ThreadPoolExecutor() as pool:
                jobs = [pool.submit(make_footage, files["exact"], 900),
                        pool.submit(make_footage, files["phone"], 900, retime=60.2)]  # fmt: skip
                for job in jobs:
                    job.result()
            (folder / "ready").touch()
    return files
