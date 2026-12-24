"""Running ffmpeg as a child that can never outlive the worker."""

import ctypes
import os
import signal
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

_PR_SET_PDEATHSIG = 1
_libc = ctypes.CDLL(None, use_errno=True)


class Cancelled(Exception):
    pass


class FfmpegError(Exception):
    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def _die_with_parent() -> None:
    """Runs in the child before ffmpeg starts: the kernel kills it if the worker dies."""
    parent = os.getppid()
    _libc.prctl(_PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0)
    if os.getppid() != parent:  # the worker died in between
        os._exit(1)


def run_ffmpeg(
    args: Sequence[str], log: Path, cwd: Path, on_frame: Callable[[int], None] | None = None
) -> list[str]:
    """Run to the end and return what ffmpeg complained about, even when it says it succeeded."""
    with log.open("a", encoding="utf-8") as errors:
        errors.write(f"\n$ {' '.join(args)}\n")
        errors.flush()
        began = errors.tell()
        with subprocess.Popen(  # noqa: S603
            args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors, text=True,
            cwd=cwd, preexec_fn=_die_with_parent,
        ) as proc:  # fmt: skip
            assert proc.stdout is not None  # noqa: S101
            try:
                for line in proc.stdout:
                    key, _, value = line.strip().partition("=")
                    if key == "frame" and on_frame:
                        on_frame(int(value))
                proc.wait()
            except BaseException:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise
    with log.open("rb") as file:
        file.seek(began)
        said = file.read().decode("utf-8", errors="replace").strip().splitlines()
    if proc.returncode != 0:
        raise FfmpegError(said[-1] if said else f"ffmpeg stopped with code {proc.returncode}")
    return said
