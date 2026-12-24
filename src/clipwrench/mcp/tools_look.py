"""Projects, media and looking at footage."""

from fractions import Fraction
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field

from clipwrench.core import analysis, jobs, pictures
from clipwrench.core.errors import UserError
from clipwrench.core.paths import media_root
from clipwrench.core.pictures import Shot, composed
from clipwrench.core.project import Project
from clipwrench.core.render_plan import known_tracks
from clipwrench.core.timeline import Format, Timeline
from clipwrench.mcp.app import (
    ADDS,
    READS,
    UNTRUSTED,
    MediaId,
    ProjectId,
    WaitSeconds,
    tool,
    wait_for,
)
from clipwrench.mcp.sdk import Image

Source = Annotated[
    str, Field(description="A media ID, 'timeline', or a finished file such as 'output/x.mp4'")
]


def _listed(p: Project) -> dict[str, Any]:
    entry: dict[str, Any] = {"id": p.id, "revision": p.timeline().revision}
    if more := [e.id for e in p.edits()]:
        entry["more_edits"] = more
    return entry


@tool(READS)
def project_list() -> dict[str, Any]:
    """List projects, and folders of footage that are not projects yet. Start here."""
    root = media_root()
    projects = Project.all()
    known = {p.id for p in projects}
    folders = [f.name for f in root.iterdir() if f.is_dir() and not f.name.startswith(".")]
    waiting = sorted(name for name in folders if name not in known)
    return {
        "folder": str(root),
        "projects": [_listed(p) for p in projects],
        "folders_without_a_project": waiting,
        "hint": "The user puts footage in a subfolder here. project_create adopts one by name.",
    }


@tool(ADDS)
def project_create(
    name: Annotated[str, Field(min_length=1, max_length=100, description="The folder's name")],
    width: int | None = None,
    height: int | None = None,
    fps_numerator: int | None = None,
    fps_denominator: int = 1,
) -> dict[str, Any]:
    """Make a project, or adopt a folder the user already filled with footage.

    Leave size and rate out to match the best footage. Set them only if the user wants a certain
    format. For a short from footage that already has a project, use edit_create.
    """
    fmt = None
    if width or height or fps_numerator:
        if not (width and height and fps_numerator):
            raise UserError("A format needs width, height and fps_numerator.", "Give all three.")
        if not (16 <= width <= 8192 and 16 <= height <= 8192) or width % 2 or height % 2:
            raise UserError(f"{width}x{height} can't be used.", "Use even numbers, 16 to 8192.")
        if fps_denominator < 1 or not 1 <= Fraction(fps_numerator, fps_denominator) <= 120:
            raise UserError("That frame rate can't be used.", "Use 1 to 120 frames per second.")
        fmt = Format(width=width, height=height, fps=(fps_numerator, fps_denominator))
    project = Project.create(name, fmt)
    return {"project": project.id, "folder": str(project.folder),
            "files_found": len(project.files()), "next": "Call media_scan."}  # fmt: skip


SHAPES = {"vertical": (1080, 1920), "square": (1080, 1080)}


@tool(ADDS)
def edit_create(
    project: ProjectId,
    name: Annotated[str, Field(min_length=1, max_length=80, description="Such as 'short-1'")],
    shape: Annotated[
        Literal["same", "vertical", "square"],
        Field(description="vertical is 1080x1920, for shorts, reels and stories"),
    ] = "same",
    start_from: Annotated[
        Literal["empty", "copy"], Field(description="copy begins with this edit's timeline")
    ] = "empty",
) -> dict[str, Any]:
    """Make another edit of the same footage, such as a short from a long video. The edit you
    give stays as it is. Media IDs and transcripts are shared, so nothing is scanned again. In a
    vertical or square edit, wide clips fill the frame: choose what stays in view with
    adjust_clip and its zoom."""
    made = Project.open(project).add_edit(name, SHAPES.get(shape), start_from == "copy")
    t = made.timeline()
    return {"project": made.id, "revision": t.revision, "format": _format(t),
            "clips": len(t.video), "next": "Use this project ID in every call for it."}  # fmt: skip


@tool(READS)
def project_open(project: ProjectId) -> dict[str, Any]:
    """Pick up a project: its format, length, media, finished files and recent jobs."""
    p = Project.open(project)
    t = p.timeline()
    finished = sorted(f.name for f in p.output.glob("*.mp4")) if p.output.is_dir() else []
    return {
        "project": p.id, "folder": str(p.folder), "revision": t.revision, "format": _format(t),
        "clips": len(t.video), "length_frames": t.frames, "length": t.timecode(t.frames),
        "media": {media_id: m.path for media_id, m in t.media.items()},
        "output_files": [f"output/{name}" for name in finished],
        "other_edits": [e.id for e in (Project(p.folder), *p.edits()) if e.id != p.id],
        "recent_jobs": [{"job_id": j["id"], "kind": j["kind"], "status": j["status"]}
                        for j in jobs.recent(5, p.id)],
        "note": UNTRUSTED,
    }  # fmt: skip


def _format(t: Timeline) -> dict[str, Any]:
    fmt = t.format
    return {"width": fmt.width, "height": fmt.height, "fps": str(fmt.rate),
            "hdr": fmt.hdr}  # fmt: skip


@tool(ADDS)
def media_scan(
    project: ProjectId,
    offset: Annotated[int, Field(ge=0)] = 0,
    limit: Annotated[int, Field(ge=1, le=100)] = 40,
) -> dict[str, Any]:
    """Examine every media file in the project folder and add new ones. Call after files change.

    Gives each file a media ID, its length in project frames, size, frame rate and sound.
    """
    p = Project.open(project)
    t, found = p.scan()
    files = []
    for item in found[offset : offset + limit]:
        entry: dict[str, Any] = {"media": item.media_id, "file": item.name}
        if item.problem:
            entry["problem"] = item.problem
        info = item.info
        if info and item.media_id:
            entry["frames"] = t.media[item.media_id].frames(t.format)
            entry["length"] = t.timecode(entry["frames"])
        if info and info.video_codec:
            entry["video"] = {"codec": info.video_codec, "width": info.width, "height": info.height,
                              "fps": str(info.rate), "measured_fps": _short(info.average_rate),
                              "variable_rate": info.variable_rate, "rotation": info.rotation,
                              "hdr": info.hdr}  # fmt: skip
        if info and info.audio_codec:
            entry["audio"] = {"codec": info.audio_codec, "channels": info.channels,
                              "sample_rate": info.sample_rate}  # fmt: skip
        files.append(entry)
    more = offset + limit < len(found)
    return {"revision": t.revision, "format": _format(t), "files": files, "total": len(found),
            "next_offset": offset + limit if more else None, "note": UNTRUSTED}  # fmt: skip


def _short(rate: Fraction | None) -> float | None:
    return round(float(rate), 3) if rate else None


class _Pictures:
    """Turns 'media ID, timeline or finished file' into frames that can be grabbed."""

    def __init__(self, project: str, source: str) -> None:
        self.project = Project.open(project)
        self.timeline = t = self.project.timeline()
        self.whole = source == "timeline"
        self.shape = (t.format.width, t.format.height)
        self.path: Path | None = None
        self.hdr: Literal["HLG", "PQ"] | None = None
        self.unseen: set[str] = set()  # clips with a blur that the stills lack
        if self.whole:
            self.total = t.frames
        elif source in t.media:
            media = t.media[source]
            if not media.has_video:
                raise UserError(f"{media.path} has no picture.", "Use the listening tools.")
            self._use(self.project.media_path(media.path))
        elif source.startswith("output/"):
            self._use(self.project.media_path(source))
        else:
            choices = ", ".join([*t.media, "timeline", "output/<file>"])
            raise UserError(f"There is no source '{source}'.", f"Use one of: {choices}.")
        if self.total < 1:
            raise UserError("There is nothing to show yet.", "Add clips to the timeline first.")

    def _use(self, path: Path) -> None:
        info, _ = self.project.probe_cached(path)
        self.path, self.shape, self.hdr = path, (info.width, info.height), info.hdr
        self.total = int((info.duration_us + 20) * self.timeline.format.rate / 1_000_000)

    def shot(self, frame: int, label: bool = False) -> Shot:
        t = self.timeline
        if not 0 <= frame < self.total:
            raise UserError(f"Frame {frame} doesn't exist.", f"Use 0 to {self.total - 1}.")
        text = f"{t.timecode(frame).partition('+')[0]}  f{frame}" if label else ""
        if self.path:
            return Shot(self.path, frame, text, self.hdr)
        clip = t.video[t.locate(frame)[0]]
        part = t.slice(frame, frame + 1)
        if len(known_tracks(part, 0, self.project.work / "cache")) < len(part.video[0].blur):
            self.unseen.add(clip.id)
        return composed(self.project, t, frame, f"{text}  {clip.id}" if label else "")

    def note(self) -> str:
        """What these stills don't show yet."""
        if not self.unseen:
            return ""
        return (f"\nNot shown yet: the blur of {', '.join(sorted(self.unseen))}. It is saved. "
                "Its path is worked out by preview_render or render_start; look again "
                "after that.")  # fmt: skip


@tool(READS)
def view_contact_sheet(
    project: ProjectId,
    source: Source,
    count: Annotated[int, Field(ge=1, le=30, description="How many stills")] = 20,
    start: Annotated[int, Field(ge=0, description="First frame of the range")] = 0,
    end: Annotated[int, Field(ge=1)] | None = None,
) -> list:  # type: ignore[type-arg]  # a bare list keeps the image out of structured content
    """See a whole clip, the timeline or a finished file at a glance: evenly spaced stills in one
    picture, each labelled with its time and frame number. Narrow start and end to look closer."""
    view = _Pictures(project, source)
    last = min(end or view.total, view.total)
    if start >= last:
        raise UserError("The range is empty.", f"Use a start below {last}.")
    count = min(count, last - start)
    picked = [start + (2 * i + 1) * (last - start) // (2 * count) for i in range(count)]
    sheet = pictures.contact_sheet([view.shot(f, label=True) for f in picked],
                                   view.timeline.format.rate, view.shape)  # fmt: skip
    text = f"{source}, frames {start} to {last}. Left to right, top to bottom: {picked}"
    text += view.note()
    return [text, Image(data=sheet, format="jpeg")]


@tool(READS)
def view_frames(
    project: ProjectId,
    source: Source,
    frames: Annotated[list[int], Field(min_length=1, max_length=8, description="Frame numbers")],
    full_size: Annotated[
        bool, Field(description="Original resolution, one frame only: for reading small text")
    ] = False,
) -> list:  # type: ignore[type-arg]
    """See exact frames, large. To see motion, ask for several frames close together."""
    if full_size and len(frames) > 1:
        raise UserError("full_size works for one frame at a time.", "Ask for a single frame.")
    view = _Pictures(project, source)
    images = pictures.frames([view.shot(f) for f in frames], view.timeline.format.rate, full_size)
    result: list[Any] = []
    for frame, data in zip(frames, images, strict=True):
        result += [f"{source} frame {frame}", Image(data=data, format="jpeg")]
    return [*result, view.note()[1:]] if view.unseen else result


@tool(ADDS)
def find_scenes(project: ProjectId, media: MediaId, wait: WaitSeconds = 30) -> dict[str, Any]:
    """Find where the picture changes abruptly inside a file. Useful for footage that was already
    edited or for screen recordings; a single phone take normally has none."""
    p = Project.open(project)
    t = p.timeline()
    done = finished_or_job(p, media, "scenes", "", wait)
    if "job_id" in done:
        return done
    starts = [round(s * t.format.rate) for s in map(Fraction, done["seconds"])]
    return {"status": "done", "scene_starts": starts[:300], "total": len(starts)}


def finished_or_job(
    p: Project,
    media_id: str,
    kind: analysis.Kind,
    variant: str,
    wait: float,
    again: bool = False,
) -> dict[str, Any]:
    """The cached result, or a job to ask about later."""
    media = p.timeline().media.get(media_id)
    if media is None:
        raise UserError(f"There is no media '{media_id}'.", "Call media_scan for the IDs.")
    cached = analysis.read(p, media, kind, variant)
    if cached is not None and not again:
        return cached
    job = wait_for(analysis.request(p, media_id, kind, variant), wait)
    if job["status"] == "done" and (cached := analysis.read(p, media, kind, variant)) is not None:
        return cached
    if job["status"] in ("failed", "cancelled"):
        raise UserError(job["error"] or "The job was cancelled.", "")
    return {"status": job["status"], "job_id": job["id"], "progress": round(job["progress"], 2),
            "next": "Still working. Call this again to pick up the result."}  # fmt: skip
