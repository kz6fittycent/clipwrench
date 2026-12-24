"""Asking for a render. The worker does it."""

import json
import re
from pathlib import Path
from typing import Any, Literal

from clipwrench import __version__
from clipwrench.core import jobs
from clipwrench.core.analysis import heard
from clipwrench.core.errors import UserError
from clipwrench.core.probe import fingerprint
from clipwrench.core.project import Project, write_atomic
from clipwrench.core.speech_models import ALIGNER_EN, WHISPER_ANY, WHISPER_EN
from clipwrench.core.timeline import Timeline, Zoom

PREVIEW_SIDE = 360  # the shorter one
Preset = Literal["source", "4k", "1080p", "vertical"]
SIZES: dict[str, tuple[int, int]] = {"4k": (3840, 2160), "1080p": (1920, 1080),
                                     "vertical": (1080, 1920)}  # fmt: skip


def resized(timeline: Timeline, preset: Preset) -> Timeline:
    """The timeline at another size. Vertical fills the tall frame by cutting off the sides."""
    if preset == "source":
        return timeline
    changed = timeline.model_copy(deep=True)
    changed.format.width, changed.format.height = SIZES[preset]
    if preset == "vertical":
        for clip in changed.video:
            clip.zoom = (clip.zoom or Zoom(scale=1)).model_copy(update={"fill": True})
    return changed


def start_render(
    project: Project,
    output_name: str | None = None,
    preview: bool = False,
    span: tuple[int, int] | None = None,
    preset: Preset = "source",
) -> str:
    """Queue the current revision, or part of it, and return the job ID at once."""
    timeline = project.timeline()
    if not timeline.video:
        raise UserError("The timeline has no clips.", "Insert at least one clip first.")
    if span and not 0 <= span[0] < span[1] <= timeline.frames:
        raise UserError(f"Frames {span[0]} to {span[1]} are not on the timeline.",
                        f"Use a range within 0 to {timeline.frames}.")  # fmt: skip
    if timeline.captions and not heard(project, timeline):
        raise UserError(
            "There are no captions to show, because nothing was transcribed.",
            "Call transcribe for the clips with speech, or use hide_captions.",
        )
    name = output_name or f"{project.plain_name}.mp4"
    if not re.fullmatch(r"[^/\0.][^/\0]{0,150}\.mp4", name):
        raise UserError(f"'{name}' can't be used as a file name.", "Use a plain name with .mp4.")
    if not preview and (other := _made_by(project, name)) not in ("", project.id):
        raise UserError(f"output/{name} was made from '{other}'.", "Give this one another name.")
    params = {"project": project.id, "revision": timeline.revision,
              "output": f"previews/{name}" if preview else name,
              "preview": preview, "span": list(span) if span else None,
              "preset": preset}  # fmt: skip
    return jobs.submit("render", params, project.id)


def _note(project: Project, output: str) -> Path:
    return project.work / "renders" / f"{output.replace('/', '-')}.json"


def _made_by(project: Project, output: str) -> str:
    """Which edit of the folder a file came from; empty if there is no such file of ours."""
    note = _note(project, output)
    if not note.exists() or not (project.output / output).exists():
        return ""
    return str(json.loads(note.read_text()).get("edit", project.folder.name))


def remember(project: Project, output: str, about: dict[str, Any]) -> None:
    """Keep what a finished file was made from, so that it can be checked later."""
    note = _note(project, output)
    note.parent.mkdir(parents=True, exist_ok=True)
    mark = fingerprint(project.output / output)
    write_atomic(note, json.dumps({**about, "fingerprint": mark}))


def made_file(project: Project, output: str) -> dict[str, Any]:
    note, file = _note(project, output), project.output / output
    if not note.exists() or not file.exists():
        raise UserError(f"output/{output} was not made by this version.", "Render it first.")
    if (other := _made_by(project, output)) != project.id:
        raise UserError(f"output/{output} was made from '{other}'.", f"Use project '{other}'.")
    made: dict[str, Any] = json.loads(note.read_text())
    if made["fingerprint"] != fingerprint(file):
        raise UserError(f"output/{output} was changed after it was rendered.", "Render it again.")
    return made


def newest_file(project: Project) -> str:
    """The last finished video of this edit."""
    finished = [f for f in project.output.glob("*.mp4") if not f.name.startswith(".")
                and _made_by(project, f.name) == project.id]  # fmt: skip
    if not finished:
        raise UserError("There is no finished file.", "Call render_start first.")
    return max(finished, key=lambda f: f.stat().st_mtime).name


def shrunk(timeline: Timeline) -> Timeline:
    """The same timeline at preview size."""
    shape = timeline.format
    scale = min(PREVIEW_SIDE / min(shape.width, shape.height), 1)
    width, height = (round(side * scale / 2) * 2 for side in (shape.width, shape.height))
    small = shape.model_copy(update={"width": width, "height": height})
    return timeline.model_copy(update={"format": small})


def rendered_timeline(project: Project, made: dict[str, Any]) -> Timeline:
    timeline = resized(project.revision(made["revision"]), made.get("preset", "source"))
    if made["span"]:
        timeline = timeline.slice(*made["span"])
    return shrunk(timeline) if made["preview"] else timeline


def _what_review_can_use(project: Project) -> list[str]:
    models = [m.name for m in (WHISPER_EN, WHISPER_ANY, ALIGNER_EN) if m.installed]
    return models + sorted(f.name for f in (project.work / "analysis").glob("*-transcript*"))


def start_review(project: Project, output: str) -> str:
    made = made_file(project, output)
    params = {"project": project.id, "output": output, "fingerprint": made["fingerprint"],
              "version": __version__, "knows": _what_review_can_use(project)}  # fmt: skip
    # A long one finishes between two calls. The same file needs no second look, unless there is
    # a new transcript or speech model, with which more can be checked.
    for job in jobs.recent(200, project.id):
        if job["kind"] == "review" and job["status"] == "done" and jobs.params_of(job) == params:
            return str(job["id"])
    return jobs.submit("review", params, project.id)
