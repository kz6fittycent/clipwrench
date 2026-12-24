"""Changing the timeline."""

from typing import Annotated, Any, Literal

from pydantic import Field

from clipwrench.core import captions, crossfade
from clipwrench.core.edits import Edit
from clipwrench.core.errors import UserError
from clipwrench.core.project import Project
from clipwrench.core.timeline import Timeline
from clipwrench.mcp.app import ADDS, READS, UNTRUSTED, ProjectId, tool
from clipwrench.mcp.tools_listen import Speech

Revision = Annotated[int, Field(ge=1, description="The revision you last saw; refused if stale")]


def _summary(t: Timeline) -> dict[str, Any]:
    return {"revision": t.revision, "clips": len(t.video), "length_frames": t.frames,
            "length": t.timecode(t.frames)}  # fmt: skip


@tool(READS)
def timeline_get(
    project: ProjectId,
    offset: Annotated[int, Field(ge=0)] = 0,
    limit: Annotated[int, Field(ge=1, le=200)] = 80,
) -> dict[str, Any]:
    """Read the timeline: every clip in order with its position, source and what is said in it,
    plus music and markers. Read `says` from top to bottom to judge the story."""
    p = Project.open(project)
    t = p.timeline()
    clips = []
    speech = Speech(p, t)
    everything = list(enumerate(zip(t.video, t.starts(), strict=True)))
    for index, (clip, start) in everything[offset : offset + limit]:
        entry: dict[str, Any] = {
            "id": clip.id, "at": start, "time": t.timecode(start),
            "media": clip.media, "in": clip.start_in, "out": clip.out,
        }  # fmt: skip
        if clip.gain_db:
            entry["gain_db"] = clip.gain_db
        look = {"zoom", "color", "stabilize", "blur", "fade_in", "fade_out", "dissolve",
                "sound_fade_in", "sound_fade_out"}  # fmt: skip
        entry.update(clip.model_dump(include=look, exclude_defaults=True))
        if clip.rate != 1:
            entry["speed"] = round(float(clip.rate), 3)
        says = speech.says(clip)
        if says is not None:
            entry["says"] = says if len(says) <= 400 else f"{says[:200]} [...] {says[-180:]}"
        if cut := speech.cut_off(index):
            entry["cuts_off_sentence_at"] = cut
        clips.append(entry)
    return {
        **_summary(t), "pacing": t.pacing, "video": clips,
        "next_offset": offset + limit if offset + limit < len(t.video) else None,
        "music": [m.model_dump(mode="json") for m in t.music],
        "titles": [m.model_dump(exclude={"lead", "tail"}) for m in t.titles],
        "captions": t.captions.model_dump() if t.captions else None,
        "loudness": t.loudness, "hdr": t.format.hdr,
        "markers": [m.model_dump() for m in t.markers],
        "problems": t.problems(), "note": UNTRUSTED,
    }  # fmt: skip


@tool(ADDS)
def timeline_edit(
    project: ProjectId,
    expected_revision: Revision,
    edits: Annotated[list[Edit], Field(min_length=1, max_length=200)],
) -> dict[str, Any]:
    """Apply edits in order, as one step: either all of them work or nothing changes.

    Positions are whole frames at the project rate. Use in and out from transcript_read for clips
    with speech. Music gain is relative to the speech; -20 suits most. Every batch can be undone.
    """
    p = Project.open(project)
    before = p.timeline()
    after = p.edit(expected_revision, edits)
    old = (
        {c.id for c in before.video} | {m.id for m in before.music} | {m.id for m in before.titles}
    )
    new = [c.id for c in after.video if c.id not in old]
    new += [m.id for m in after.music if m.id not in old]
    new += [m.id for m in after.titles if m.id not in old]
    speech = Speech(p, after)
    warnings = []
    for index in range(len(after.video)):
        for end in speech.cut_off(index):
            where = "starts" if end == "start" else "stops"
            warnings.append(f"{after.describe(index)} {where} in the middle of a sentence.")
    result = {**_summary(after), "new_ids": new, "order": [c.id for c in after.video][:200]}
    if warnings:
        result["warnings"] = warnings[:30]
        result["fix"] = "Use whole phrases from transcript_read, unless the user wants this."
    if cuts := crossfade.blends(p, after)[1]:
        result["sound_cuts_over_at"] = [after.video[i].id for i in cuts][:30]
        result["to_blend_it"] = ("Call transcribe for both clips of these dissolves. Without it, "
                                 "nobody can tell if a word would slip in.")  # fmt: skip
    if after.captions and (missing := captions.unheard(p, after)):
        result["no_captions_for"] = missing
        result["to_caption_them"] = "Call transcribe for the ones with speech."
    return result


@tool(ADDS)
def timeline_history(
    project: ProjectId,
    action: Literal["undo", "redo", "snapshot", "restore", "diff", "list"],
    expected_revision: Annotated[
        int | None, Field(description="Required for undo, redo and restore")
    ] = None,
    name: Annotated[str, Field(max_length=80, description="Snapshot name")] = "",
    compare_with: Annotated[int | None, Field(description="For diff: an older revision")] = None,
) -> dict[str, Any]:
    """Undo, redo, name a version (snapshot), go back to it (restore), or see changes (diff)."""
    p = Project.open(project)
    if action in ("undo", "redo", "restore") and expected_revision is None:
        raise UserError(f"{action} needs expected_revision.", "Read it with timeline_get.")
    if action in ("snapshot", "restore") and not name:
        raise UserError(f"{action} needs a name.", "Such as 'first cut'.")
    now = p.timeline()
    if action == "diff":
        if compare_with is None:
            raise UserError("diff needs compare_with.", f"Use a revision below {now.revision}.")
        return {
            "from": compare_with,
            "to": now.revision,
            "changes": p.diff(compare_with, now.revision),
        }
    if action == "list":
        return {**_summary(now), "can_undo": len(now.history.undo),
                "can_redo": len(now.history.redo), "snapshots": now.history.snapshots}  # fmt: skip
    if action == "snapshot":
        return {**_summary(p.snapshot(name)), "snapshot": name}
    assert expected_revision is not None  # noqa: S101
    if action == "restore":
        return _summary(p.restore(expected_revision, name))
    return _summary(p.undo(expected_revision) if action == "undo" else p.redo(expected_revision))


@tool(READS)
def timeline_validate(project: ProjectId) -> dict[str, Any]:
    """Check that the timeline can be rendered: missing or changed files, bad ranges, fades."""
    p = Project.open(project)
    t = p.timeline()
    problems = t.problems()
    for media_id in {c.media for c in t.video} | {m.media for m in t.music}:
        media = t.media[media_id]
        try:
            _, mark = p.probe_cached(p.media_path(media.path))
            if mark != media.fingerprint:
                problems.append(f"{media.path} has changed since it was added. Call media_scan.")
        except UserError as exc:
            problems.append(str(exc))
    if not t.video:
        problems.append("The timeline has no clips. Insert at least one.")
    return {**_summary(t), "ready": not problems, "problems": problems}
