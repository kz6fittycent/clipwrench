"""Rendering, jobs and the guide."""

import json
from typing import Annotated, Any

from pydantic import Field

from clipwrench.core import jobs
from clipwrench.core.errors import UserError
from clipwrench.core.pictures import Shot, contact_sheet
from clipwrench.core.project import Project
from clipwrench.core.renders import (
    Preset,
    made_file,
    rendered_timeline,
    start_render,
    start_review,
)
from clipwrench.mcp.app import (
    ADDS,
    CANCELS,
    GUIDE,
    READS,
    UNTRUSTED,
    ProjectId,
    WaitSeconds,
    tool,
    wait_for,
)
from clipwrench.mcp.sdk import Image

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
def render_start(
    project: ProjectId,
    file_name: FileName = "",
    preset: Annotated[
        Preset, Field(description="source keeps the project's size; vertical cuts off the sides")
    ] = "source",
) -> dict[str, Any]:
    """Render the finished video at full quality. Returns a job ID at once.

    The render keeps going even if this conversation ends. Follow it with job_status, then call
    review. The frame rate is always the project's.
    """
    p = Project.open(project)
    return _report(wait_for(start_render(p, file_name or None, preset=preset), 1))


@tool(ADDS)
def review(
    project: ProjectId,
    file: Annotated[
        str, Field(description="Such as output/x.mp4; the newest render if empty")
    ] = "",
    wait: WaitSeconds = 30,
) -> list:  # type: ignore[type-arg]  # pictures stay out of structured content
    """Check a finished file before you hand it over: words clipped at cuts, titles, black or
    frozen picture, loudness, peaks, music balance and sync. Also shows both sides of every cut
    and every title. Fix each problem, look at each thing to check, then render and review again."""
    p = Project.open(project)
    name = file.removeprefix("output/")
    if not name:
        finished = [f for f in p.output.glob("*.mp4") if not f.name.startswith(".")]
        if not finished:
            raise UserError("There is no finished file.", "Call render_start first.")
        name = max(finished, key=lambda f: f.stat().st_mtime).name
    made = made_file(p, name)
    job = _report(wait_for(start_review(p, name), wait))
    if job["status"] != "done":
        return [json.dumps({**job, "next": job.get("next", "Call this again for the result.")})]
    report = job["result"]
    if made["revision"] != p.timeline().revision:
        report["warning"] = "The timeline has changed since this file was rendered."
    t = rendered_timeline(p, made)
    starts = t.starts()
    moments = [n for at in starts[1:] for n in (at - 1, at)]
    moments += [min(m.start + (m.frames - m.lead - m.tail) // 2, t.frames - 1) for m in t.titles]
    moments = sorted(set(moments)) or [t.frames // 2]
    answer: list[Any] = [json.dumps({**report, "note": UNTRUSTED}, ensure_ascii=False)]
    for at in range(0, min(len(moments), 90), 30):
        part = moments[at : at + 30]
        shots = [Shot(p.output / name, n, f"{t.timecode(n).partition('+')[0]}  f{n}", t.format.hdr)
                 for n in part]  # fmt: skip
        sheet = contact_sheet(shots, t.format.rate, (t.format.width, t.format.height))
        answer += [f"Cuts and titles, at frames {part}", Image(data=sheet, format="jpeg")]
    if len(moments) > 90:
        answer.append(f"{len(moments) - 90} more moments not shown. Use view_contact_sheet.")
    return answer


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
    part = f"r{t.revision}" if whole else f"r{t.revision}-{start}-{last}"
    name = f"{p.edit_name}-{part}.mp4" if p.edit_name else f"{part}.mp4"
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
