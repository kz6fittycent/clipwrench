"""The user's own defaults, kept where updates don't touch them."""

import json
from pathlib import Path
from typing import get_args

from pydantic import ValidationError

from clipwrench.core.errors import UserError
from clipwrench.core.paths import state_dir
from clipwrench.core.timeline import Model, Pacing


class Settings(Model):
    pacing: Pacing = "relaxed"


def _file() -> Path:
    return state_dir() / "settings.json"


def load() -> Settings:
    try:
        return Settings.model_validate_json(_file().read_text(encoding="utf-8"))
    except (FileNotFoundError, ValidationError):
        return Settings()


def check_pacing(value: str) -> None:
    choices = get_args(Pacing)
    if value not in choices:
        raise UserError(f"There is no pacing '{value}'.", f"Use one of: {', '.join(choices)}.")


def set_pacing(value: str) -> None:
    """The pacing that new projects start with."""
    check_pacing(value)
    part = _file().with_suffix(".part")
    part.write_text(json.dumps({**load().model_dump(), "pacing": value}), encoding="utf-8")
    part.replace(_file())
