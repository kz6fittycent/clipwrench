"""Asking for a render. The worker does it."""

import re

from clipwrench.core import jobs
from clipwrench.core.errors import UserError
from clipwrench.core.project import Project

PREVIEW_HEIGHT = 360


def start_render(
    project: Project,
    output_name: str | None = None,
    preview: bool = False,
    span: tuple[int, int] | None = None,
) -> str:
    """Queue the current revision, or part of it, and return the job ID at once."""
    timeline = project.timeline()
    if not timeline.video:
        raise UserError("The timeline has no clips.", "Insert at least one clip first.")
    if span and not 0 <= span[0] < span[1] <= timeline.frames:
        raise UserError(f"Frames {span[0]} to {span[1]} are not on the timeline.",
                        f"Use a range within 0 to {timeline.frames}.")  # fmt: skip
    name = output_name or f"{project.id}.mp4"
    if not re.fullmatch(r"[^/\0.][^/\0]{0,150}\.mp4", name):
        raise UserError(f"'{name}' can't be used as a file name.", "Use a plain name with .mp4.")
    params = {"project": project.id, "revision": timeline.revision,
              "output": f"previews/{name}" if preview else name,
              "preview": preview, "span": list(span) if span else None}  # fmt: skip
    return jobs.submit("render", params, project.id)
