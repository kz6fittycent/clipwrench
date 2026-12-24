"""Plain words for what is going on, shared by the terminal screen and the commands."""

import json
import time
from fractions import Fraction
from typing import Any

from clipwrench.core.timeline import Timeline

TOOL_WORDS = {
    "analyze_audio": "measured the sound",
    "captions_export": "wrote captions",
    "edit_create": "started another edit",
    "find_scenes": "looked for scene changes",
    "find_silence": "looked for pauses",
    "guide": "read the guide",
    "job_cancel": "cancelled a job",
    "job_list": "checked the jobs",
    "job_status": "checked a job",
    "media_scan": "looked through the footage",
    "preview_render": "started a preview",
    "project_create": "started a project",
    "project_export": "exported the project",
    "project_list": "listed the projects",
    "project_open": "opened the project",
    "publish_kit": "put together what goes with the video",
    "render_start": "started the final render",
    "review": "started checking the result",
    "thumbnail_create": "made a thumbnail",
    "timeline_edit": "edited the timeline",
    "timeline_get": "read the timeline",
    "timeline_history": "used the edit history",
    "timeline_validate": "checked the timeline",
    "transcribe": "asked for a transcript",
    "transcript_read": "read the transcript",
    "view_contact_sheet": "looked at an overview of a clip",
    "view_frames": "looked at frames",
}

STATUS_WORDS = {"queued": "waiting", "running": "working", "done": "done", "failed": "failed",
                "cancelled": "cancelled", "interrupted": "stopped halfway"}  # fmt: skip


def clean(text: str) -> str:
    """One line without control characters: names come from files and from other programs."""
    return "".join(c if c.isprintable() else " " for c in text).strip()


def length(timeline: Timeline) -> str:
    seconds = int(timeline.frames / Fraction(*timeline.format.fps))
    return f"{seconds // 60}:{seconds % 60:02}"


def ago(moment: float) -> str:
    seconds = max(0, int(time.time() - moment))
    for size, word in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            count = seconds // size
            return f"{count} {word}{'s' if count > 1 else ''} ago"
    return "just now"


def job_words(job: dict[str, Any]) -> str:
    """What a job makes."""
    params = json.loads(job["params"])
    if job["kind"] == "render":
        kind = "Preview" if params.get("preview") else "Render"
        return clean(f"{kind} {str(params.get('output', '')).removeprefix('previews/')}")
    if job["kind"] == "review":
        return clean(f"Check {params.get('output', '')}")
    return clean(str(job["kind"]).replace("_", " ").capitalize())
