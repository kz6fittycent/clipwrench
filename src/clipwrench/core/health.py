"""Is everything in place? Each check says what is wrong and how to fix it."""

import os
import shutil
import subprocess
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from clipwrench import APP_NAME
from clipwrench.core import activity, encoders, titles
from clipwrench.core.errors import UserError
from clipwrench.core.paths import media_root, state_dir
from clipwrench.core.render_plan import REQUIRED_FILTERS
from clipwrench.core.speech_models import needed_for
from clipwrench.core.timeline import Title

Status = Literal["ok", "note", "problem"]


@dataclass(frozen=True)
class Check:
    status: Status
    name: str
    detail: str
    fix: str = ""


def _writable(folder: Path) -> None:
    probe = folder / f".{uuid.uuid4().hex}"
    probe.touch()
    probe.unlink()


def _folder() -> Check:
    try:
        root = media_root()
        _writable(root)
    except OSError as exc:
        return Check("problem", "Footage folder", f"can't be written ({exc.strerror})",
                     f"Run: snap connect {APP_NAME}:home")  # fmt: skip
    free = shutil.disk_usage(root).free / 1e9
    if free < 10:
        return Check("problem" if free < 2 else "note", "Footage folder",
                     f"{root}, only {free:.1f} GB free",
                     "Free some disk space. 4K video needs tens of gigabytes.")  # fmt: skip
    return Check("ok", "Footage folder", f"{root}, {free:.0f} GB free")


def _state() -> Check:
    try:
        _writable(state_dir())
        activity.clients()
    except Exception as exc:
        return Check("problem", "Job list", f"can't be used ({exc})",
                     f"Move {state_dir()} away and start again.")  # fmt: skip
    return Check("ok", "Job list", "ready")


def _ffmpeg() -> Check:
    try:
        version = encoders.ffmpeg_version()
        missing = encoders.missing_filters(REQUIRED_FILTERS)
    except (OSError, subprocess.SubprocessError, UserError) as exc:
        return Check("problem", "ffmpeg", f"doesn't start ({exc})", "Reinstall the app.")
    if missing:
        return Check("problem", "ffmpeg", f"lacks {', '.join(missing)}",
                     "Use the ffmpeg that comes with the snap.")  # fmt: skip
    return Check("ok", "ffmpeg", version.split(" Copyright")[0])


def _titles() -> Check:
    try:
        for text in ("Title 1:", "你好", "🔧"):
            titles.draw(Title(id="t1", start=0, frames=1, lines=[text]), 640, 360)
    except UserError as exc:
        return Check("problem", "Title fonts", str(exc), "Reinstall the app.")
    return Check("ok", "Title fonts", "ready")


def _encoding() -> Check:
    chosen, tried = encoders.choose_encoder()
    if chosen is None:
        return Check("problem", "Video encoding", "no encoder works here", "Reinstall the app.")
    if chosen.name.startswith("lib"):
        reasons = "; ".join(f"{t.name}: {t.detail}" for t in tried if not t.works)
        return Check("note", "Video encoding", f"with the processor ({chosen.name}), so slower",
                     "Fine if you have no graphics card. NVIDIA needs driver 570 or newer. "
                     f"Tried first: {reasons[:300]}")  # fmt: skip
    hdr, _ = encoders.choose_encoder(hdr=True)
    more = "" if hdr is None else f", HDR with {hdr.name}"
    return Check("ok", "Video encoding", f"with the graphics card ({chosen.name}{more})")


def _speech() -> Check:
    missing = [m for m in needed_for("en") if not m.installed]
    if missing:
        size = sum(m.megabytes for m in missing)
        return Check("note", "Speech recognition", f"not downloaded yet ({size} MB)",
                     "Nothing to do. Your AI asks you before it downloads this.")  # fmt: skip
    return Check("ok", "Speech recognition", "ready for English")


def _drives() -> Check | None:
    if not os.environ.get("SNAP"):
        return None
    ask = ["snapctl", "is-connected", "removable-media"]
    done = subprocess.run(ask, capture_output=True, check=False)  # noqa: S603
    if done.returncode == 0:
        return Check("ok", "External drives", "allowed")
    return Check("note", "External drives", "not allowed, which is the default",
                 "Only if your footage is on one: "
                 f"sudo snap connect {APP_NAME}:removable-media")  # fmt: skip


def _ai() -> Check:
    found = activity.clients()
    if not found:
        return Check("note", "AI", "none has connected yet", f"Run: {APP_NAME} connect")
    now = [c.name for c in found if c.connected]
    if now:
        return Check("ok", "AI", f"connected: {', '.join(now)}")
    return Check("ok", "AI", f"{found[0].name} was connected before; none right now")


CHECKS: tuple[Callable[[], Check | None], ...] = (
    _folder, _state, _ffmpeg, _titles, _encoding, _speech, _drives, _ai)  # fmt: skip


def checks() -> Iterator[Check]:
    for check in CHECKS:
        if found := check():
            yield found
