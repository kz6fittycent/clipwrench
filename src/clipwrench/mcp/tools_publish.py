"""What goes with the video: thumbnail, captions, chapters, texts, and a project for editors."""

import json
import re
import shutil
from typing import Annotated, Any, Literal

from pydantic import Field

from clipwrench.core import captions, exports, posters, publish
from clipwrench.core.analysis import Word
from clipwrench.core.errors import UserError
from clipwrench.core.pictures import composed, frames
from clipwrench.core.project import Project, write_atomic
from clipwrench.core.renders import made_file, newest_file, rendered_timeline
from clipwrench.core.timeline import Clip, Line, Timeline, Title
from clipwrench.mcp.app import ADDS, UNTRUSTED, ProjectId, tool
from clipwrench.mcp.sdk import Image
from clipwrench.mcp.tools_listen import Speech

AROUND = 10.0  # seconds of speech shown with a thumbnail
# People say these about things that did not make it into the final result.
REJECTED = re.compile(
    r"\b(did(n't| not) (work|fit)|does(n't| not) (work|fit)|won't (work|fit)|wrong|mistake|failed|"
    r"prototype|first (try|attempt|version)|test (fit|piece|version)|start(ing)? over|redo|scrap|"
    r"mess(ed)? up|not (good|right|happy)|too (small|big|short|long|thin|loose|tight)|ruined|"
    r"broke|cracked|old one)\b", re.IGNORECASE,
)  # fmt: skip


def _output(p: Project, name: str, ending: str) -> str:
    name = name or p.plain_name
    if not re.fullmatch(r"[^/\0.][^/\0]{0,120}", name):
        raise UserError(f"'{name}' can't be used as a file name.", "Use a plain name.")
    p.output.mkdir(exist_ok=True)
    return name if name.endswith(ending) else name + ending


@tool(ADDS)
def thumbnail_create(
    project: ProjectId,
    frame: Annotated[int, Field(ge=0)],
    source: Annotated[str, Field(description="'timeline' or a media ID")] = "timeline",
    lines: Annotated[
        list[Line], Field(max_length=2, description="Large text, up to about 4 words a line")
    ] = [],  # noqa: B006
    look: Annotated[
        posters.Look | None, Field(description="Fonts, colors and effects; plain if left out")
    ] = None,
    file_name: str = "",
) -> list:  # type: ignore[type-arg]
    """Make a thumbnail from one frame, with large text if wanted, plain or with a striking look.
    It comes back with what is said around that moment: read it, to be sure this shows the real
    result and not a failed attempt. Look at the picture too, and change it until it is good."""
    p = Project.open(project)
    t = p.timeline()
    if source == "timeline":
        if not 0 <= frame < t.frames:
            raise UserError(f"Frame {frame} is not on the timeline.", f"Use 0 to {t.frames - 1}.")
        clip = t.video[t.locate(frame)[0]]
        at = clip.source_frame(frame - t.starts()[t.locate(frame)[0]])
        base = t.model_copy(update={"titles": [], "captions": None})
    elif source in t.media and t.media[source].has_video:
        total = t.media[source].frames(t.format)
        if frame >= total:
            raise UserError(f"Frame {frame} doesn't exist.", f"Use 0 to {total - 1}.")
        clip = Clip.model_validate({"id": "c0", "media": source, "in": 0, "out": total})
        base, at = t.model_copy(update={"video": [clip], "titles": [], "captions": None}), frame
    else:
        raise UserError(f"There is no picture source '{source}'.", "Use 'timeline' or a media ID.")
    fmt = t.format
    scale = min(1280 / max(fmt.width, fmt.height), 1)
    size = {"width": round(fmt.width * scale / 2) * 2, "height": round(fmt.height * scale / 2) * 2}
    base = base.model_copy(update={"format": fmt.model_copy(update={**size, "hdr": None})})
    if lines and look is None:
        base.titles = [Title(id="t0", start=frame, frames=1, lines=lines, style="title")]
    picture = frames([composed(p, base, frame)], fmt.rate, full_size=True)[0]
    if look is not None:
        picture = posters.poster(picture, lines, look)
    name = _output(p, file_name or f"{p.plain_name}-thumbnail", ".jpg")
    (p.output / name).write_bytes(picture)

    about: dict[str, Any] = {"file": f"output/{name}", "media": clip.media, "source_frame": at}
    speech = Speech(p, base)
    words = speech.words.get(clip.media)
    if words is None:
        about["said_around"] = None
        about["check"] = "This clip has no transcript. Make sure it shows the finished result."
    else:
        moment = at / float(fmt.rate)
        said = " ".join(w.text for w in words if abs((w.start + w.end) / 2 - moment) < AROUND)
        about["said_around"] = said
        if doubt := REJECTED.search(said):
            about["warning"] = (f"Near this frame someone says '{doubt[0]}'. It may show a "
                                "rejected attempt. Read said_around, and pick another frame if "
                                "so.")  # fmt: skip
        about["note"] = UNTRUSTED
    return [json.dumps(about, ensure_ascii=False), Image(data=picture, format="jpeg")]


def _words(p: Project, t: Timeline) -> dict[str, list[Word]]:
    return Speech(p, t).words


@tool(ADDS)
def captions_export(project: ProjectId, file_name: str = "") -> dict[str, Any]:
    """Write captions of the timeline as SRT and VTT, and a chapter list from its markers. They
    match the current timeline, so do this after the last edit. Read the captions for wrong
    names and terms: they come from speech recognition."""
    p = Project.open(project)
    t = p.timeline()
    words = _words(p, t)
    missing = {t.media[c.media].path for c in t.video
               if t.media[c.media].has_audio and c.media not in words}  # fmt: skip
    found = captions.cues(captions.spoken(t, words))
    result: dict[str, Any] = {"revision": t.revision, "captions": len(found), "files": []}
    if found:
        for ending, text in ((".srt", captions.srt(found)), (".vtt", captions.vtt(found))):
            name = _output(p, file_name, "") + ending
            write_atomic(p.output / name, text)
            result["files"].append(f"output/{name}")
        result["text"] = " ".join(" ".join(c.lines) for c in found)[:6000]
    if missing:
        result["without_transcript"] = sorted(missing)
    if t.markers:
        text, problems = captions.chapters(t)
        name = _output(p, file_name, "") + "-chapters.txt"
        write_atomic(p.output / name, text + "\n")
        result["files"].append(f"output/{name}")
        result["chapters"], result["chapter_problems"] = text, problems
    if not result["files"]:
        raise UserError("There is nothing to write.",
                        "Call transcribe on the clips, or add markers for chapters.")  # fmt: skip
    return {**result, "note": UNTRUSTED}


@tool(ADDS)
def publish_kit(
    project: ProjectId,
    title: Annotated[str, Field(description="Up to 100 characters")],
    description: Annotated[str, Field(description="Chapters are added at its end")],
    tags: Annotated[list[str], Field(max_length=60)] = [],  # noqa: B006
    short_caption: Annotated[
        str, Field(description="A line or two with hashtags, for TikTok and the like")
    ] = "",
    thumbnail: Annotated[
        str, Field(description="Made by thumbnail_create; finds it if empty")
    ] = "",
    file: Annotated[str, Field(description="The finished video; the newest if empty")] = "",
) -> dict[str, Any]:
    """Put all that goes with a finished video in one folder: title, description, chapters, tags,
    captions and thumbnail, ready for the user to upload by hand. Nothing is sent anywhere. The
    captions and chapters are those of that file. Calling it again replaces the kit."""
    p = Project.open(project)
    name = file.removeprefix("output/") or newest_file(p)
    made = made_file(p, name)
    if made["preview"]:
        raise UserError(f"output/{name} is a preview.", "Use render_start for the finished video.")
    t = rendered_timeline(p, made)
    chapters, problems = captions.chapters(t) if t.markers else ("", [])
    title, tags = publish.tidy(title), publish.clean_tags(tags)
    text = publish.with_chapters(publish.tidy(description), "" if problems else chapters)
    short = publish.tidy(short_caption)
    publish.check(title, text, tags, short)

    picture = thumbnail.removeprefix("output/") or f"{p.plain_name}-thumbnail.jpg"
    if "/" in picture or not picture.endswith(".jpg") or picture.startswith("."):
        raise UserError(f"'{thumbnail}' is not a thumbnail.", "Use a file from thumbnail_create.")
    if thumbnail and not (p.output / picture).is_file():
        raise UserError(f"There is no output/{picture}.", "Call thumbnail_create first.")

    words = _words(p, t)
    cues = captions.cues(captions.spoken(t, words))
    files = {"title.txt": title, "description.txt": text, "tags.txt": ", ".join(tags),
             "short caption.txt": short,
             "captions.srt": captions.srt(cues) if cues else ""}  # fmt: skip
    folder = p.output / f"{name.removesuffix('.mp4')} - publish"
    folder.mkdir(exist_ok=True)
    missing = []
    for each, content in files.items():
        if content:
            write_atomic(folder / each, content.rstrip("\n") + "\n")
        else:
            (folder / each).unlink(missing_ok=True)  # from an earlier kit
            missing.append(each)
    if (p.output / picture).is_file():
        shutil.copyfile(p.output / picture, folder / "thumbnail.jpg")
    else:
        (folder / "thumbnail.jpg").unlink(missing_ok=True)
        missing.append("thumbnail.jpg")
    result: dict[str, Any] = {
        "video": f"output/{name}", "folder": f"output/{folder.name}",
        "files": sorted(f.name for f in folder.iterdir()), "left_out": missing,
        "chapters_added": bool(chapters) and not problems,
    }  # fmt: skip
    if problems:
        result["chapter_problems"] = problems
    silent = {t.media[c.media].path for c in t.video
              if t.media[c.media].has_audio and c.media not in words}  # fmt: skip
    if silent:
        result["without_transcript"] = sorted(silent)
    if made["revision"] != p.timeline().revision:
        result["warning"] = "The timeline has changed since this video was rendered."
    return result


@tool(ADDS)
def project_export(
    project: ProjectId,
    format: Annotated[
        Literal["mlt", "otio"], Field(description="mlt for Shotcut and Kdenlive")
    ] = "mlt",
    file_name: str = "",
) -> dict[str, Any]:
    """Save the timeline for a manual editor. It points at the original files. Cuts, gains and
    music carry over; the result lists what does not."""
    p = Project.open(project)
    t = p.timeline()
    if not t.video:
        raise UserError("The timeline has no clips.", "Insert at least one clip first.")
    name = _output(p, file_name, f".{format}")
    write_atomic(p.output / name, exports.mlt(p, t) if format == "mlt" else exports.otio(p, t))
    return {"file": f"output/{name}", "not_carried_over": exports.left_out(t)}
