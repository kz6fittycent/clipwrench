"""Rendering, jobs and the guide."""

import json
from typing import Annotated, Any

from pydantic import Field

from clipwrench.core import jobs
from clipwrench.core.errors import UserError
from clipwrench.core.project import Project
from clipwrench.core.renders import start_render
from clipwrench.mcp.app import ADDS, CANCELS, GUIDE, READS, ProjectId, WaitSeconds, tool, wait_for

FileName = Annotated[
    str, Field(max_length=150, description="Ends in .mp4; the project's name if empty")
]


def _report(job: dict[str, Any]) -> dict[str, Any]:
    result = {"job_id": job["id"], "kind": job["kind"], "project": job["project"],
              "status": job["status"], "progress": round(job["progress"], 3)}  # fmt: skip
    if job["result"]:
        result["result"] = json.loads(job["result"])
    if job["error"]:
        result["error"] = job["error"]
    if job["status"] == "interrupted":
        result["next"] = "It was stopped partway. Start it again and finished parts are reused."
    return result


@tool(ADDS)
def render_start(project: ProjectId, file_name: FileName = "") -> dict[str, Any]:
    """Render the finished video at full quality. Returns a job ID at once.

    The render keeps going even if this conversation ends. Follow it with job_status.
    """
    p = Project.open(project)
    return _report(wait_for(start_render(p, file_name or None), 1))


@tool(ADDS)
def preview_render(
    project: ProjectId,
    start: Annotated[int, Field(ge=0, description="First timeline frame")] = 0,
    end: Annotated[int, Field(ge=1)] | None = None,
    wait: WaitSeconds = 30,
) -> dict[str, Any]:
    """Render a small, quick version for the user to watch, whole or in part. It is saved in the
    project's output/previews folder. You can look at it too, as output/previews/<file>."""
    p = Project.open(project)
    t = p.timeline()
    last = min(end or t.frames, t.frames)
    whole = start == 0 and last == t.frames
    name = f"r{t.revision}.mp4" if whole else f"r{t.revision}-{start}-{last}.mp4"
    job_id = start_render(p, name, preview=True, span=None if whole else (start, last))
    return _report(wait_for(job_id, wait))


@tool(READS)
def job_status(job_id: str, wait: WaitSeconds = 0) -> dict[str, Any]:
    """Ask how a job is going, from any conversation. Set wait to be told when it ends."""
    return _report(wait_for(job_id, wait))


@tool(READS)
def job_list(
    project: Annotated[str, Field(description="Only this project; all if empty")] = "",
    limit: Annotated[int, Field(ge=1, le=50)] = 15,
) -> dict[str, Any]:
    """List recent jobs, newest first: renders, transcripts and other analysis."""
    found = jobs.recent(limit, project or None)
    return {"jobs": [{k: v for k, v in _report(j).items() if k != "result"} for j in found]}


@tool(CANCELS)
def job_cancel(job_id: str) -> dict[str, Any]:
    """Stop a job. Its unfinished file is removed; finished parts stay cached for next time."""
    if jobs.get(job_id) is None:
        raise UserError(f"There is no job '{job_id}'.", "See job_list.")
    jobs.cancel(job_id)
    return _report(wait_for(job_id, 5))


@tool(READS)
def guide() -> str:
    """How to edit well with these tools: the order of work, how to cut speech cleanly, and
    editorial defaults. Read this once before your first edit."""
    return GUIDE
