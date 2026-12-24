"""Where things live, inside and outside the snap."""

import os
import pwd
from pathlib import Path

from clipwrench import APP_NAME, APP_TITLE


def real_home() -> Path:
    """The user's real home. Under strict confinement $HOME points into ~/snap."""
    snap_home = os.environ.get("SNAP_REAL_HOME")
    return Path(snap_home) if snap_home else Path(pwd.getpwuid(os.getuid()).pw_dir)


def media_root() -> Path:
    override = os.environ.get("CLIPWRENCH_MEDIA")
    root = Path(override) if override else real_home() / "Videos" / APP_TITLE
    root.mkdir(parents=True, exist_ok=True)
    return root


def state_dir() -> Path:
    """Survives snap refreshes: SNAP_USER_COMMON is not versioned."""
    common = os.environ.get("SNAP_USER_COMMON")
    state = Path(common) / "state" if common else real_home() / ".local/state" / APP_NAME
    state.mkdir(parents=True, exist_ok=True)
    return state
