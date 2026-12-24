"""Edit operations. A batch is applied to a copy: all of it works, or nothing changes."""

from typing import Annotated, Literal

from pydantic import Field, ValidationError

from clipwrench.core.errors import UserError
from clipwrench.core.timeline import Clip, Frame, Gain, Marker, Model, Music, Pacing, Timeline


class InsertClip(Model):
    op: Literal["insert_clip"]
    media: str
    start_in: Frame = Field(alias="in", description="First source frame, at the project rate")
    out: Annotated[int, Field(gt=0, strict=True, description="Source frame after the last one")]
    index: Annotated[int, Field(ge=0)] | None = Field(
        default=None, description="Position in the track; the end if left out"
    )
    gain_db: Gain = 0.0


class TrimClip(Model):
    op: Literal["trim_clip"]
    id: str
    start_in: Frame | None = Field(default=None, alias="in")
    out: Annotated[int, Field(gt=0, strict=True)] | None = None


class SplitClip(Model):
    op: Literal["split_clip"]
    id: str
    offset: Annotated[int, Field(gt=0, strict=True, description="Frames from the clip's start")]


class MoveClip(Model):
    op: Literal["move_clip"]
    id: str
    index: Annotated[int, Field(ge=0, description="Position after the move")]


class Remove(Model):
    op: Literal["remove"]
    id: str = Field(description="A clip or music ID")


class SetGain(Model):
    op: Literal["set_gain"]
    id: str = Field(description="A clip or music ID")
    gain_db: Gain


class AddMusic(Model):
    op: Literal["add_music"]
    media: str
    start: Frame = 0
    start_in: Frame = Field(default=0, alias="in")
    out: Annotated[int, Field(gt=0, strict=True)]
    gain_db: Gain = -20.0
    fade_in: Frame = 0
    fade_out: Frame = 0


class AddMarker(Model):
    op: Literal["add_marker"]
    frame: Frame
    label: Annotated[str, Field(min_length=1, max_length=200)]


class SetPacing(Model):
    op: Literal["set_pacing"]
    pacing: Pacing = Field(
        description="relaxed: whole sentences, pauses kept. brisk: also cuts at pauses over "
        "0.6 seconds. tight: cuts at every pause, for fast jump cuts"
    )


Edit = Annotated[
    InsertClip
    | TrimClip
    | SplitClip
    | MoveClip
    | Remove
    | SetGain
    | AddMusic
    | AddMarker
    | SetPacing,
    Field(discriminator="op"),
]


def _find(items: list[Clip] | list[Music], item_id: str) -> int | None:
    return next((i for i, item in enumerate(items) if item.id == item_id), None)


def _clip_index(timeline: Timeline, item_id: str) -> int:
    index = _find(timeline.video, item_id)
    if index is None:
        known = ", ".join(c.id for c in timeline.video[:30]) or "none"
        raise UserError(f"there is no clip '{item_id}'.", f"Clips: {known}.")
    return index


def _new_id(timeline: Timeline, prefix: str) -> str:
    timeline.next_id += 1
    return f"{prefix}{timeline.next_id - 1}"


def _apply(timeline: Timeline, edit: Edit) -> None:
    video = timeline.video
    match edit:
        case InsertClip():
            at = len(video) if edit.index is None else edit.index
            if at > len(video):
                raise UserError(f"index {at} is past the end.", f"Use 0 to {len(video)}.")
            new = {"id": _new_id(timeline, "c"), "media": edit.media, "in": edit.start_in}
            video.insert(at, Clip.model_validate({**new, "out": edit.out, "gain_db": edit.gain_db}))
        case TrimClip():
            i = _clip_index(timeline, edit.id)
            changed = video[i].model_dump()
            if edit.start_in is not None:
                changed["in"] = edit.start_in
            if edit.out is not None:
                changed["out"] = edit.out
            video[i] = Clip.model_validate(changed)
        case SplitClip():
            i = _clip_index(timeline, edit.id)
            clip = video[i]
            if edit.offset >= clip.frames:
                raise UserError(
                    f"offset {edit.offset} is outside clip {clip.id}.",
                    f"It has {clip.frames} frames, so use 1 to {clip.frames - 1}.",
                )
            middle = clip.start_in + edit.offset
            tail = clip.model_copy(update={"id": _new_id(timeline, "c"), "start_in": middle})
            video[i : i + 1] = [clip.model_copy(update={"out": middle}), tail]
        case MoveClip():
            clip = video.pop(_clip_index(timeline, edit.id))
            if edit.index > len(video):
                raise UserError(f"index {edit.index} is past the end.", f"Use 0 to {len(video)}.")
            video.insert(edit.index, clip)
        case Remove():
            music = _find(timeline.music, edit.id)
            if music is not None:
                del timeline.music[music]
            else:
                del video[_clip_index(timeline, edit.id)]
        case SetGain():
            music = _find(timeline.music, edit.id)
            if music is not None:
                timeline.music[music].gain_db = edit.gain_db
            else:
                video[_clip_index(timeline, edit.id)].gain_db = edit.gain_db
        case AddMusic():
            fields = edit.model_dump(exclude={"op"})
            timeline.music.append(
                Music.model_validate({"id": _new_id(timeline, "a"), **fields}),
            )
        case AddMarker():
            timeline.markers.append(Marker(frame=edit.frame, label=edit.label))
            timeline.markers.sort(key=lambda marker: marker.frame)
        case SetPacing():
            timeline.pacing = edit.pacing


def apply_edits(timeline: Timeline, edits: list[Edit]) -> Timeline:
    result = timeline.model_copy(deep=True)
    for number, edit in enumerate(edits, 1):
        try:
            _apply(result, edit)
        except UserError as exc:
            where = f"Edit {number} ({edit.op})"
            raise UserError(exc.what, f"{exc.fix} Nothing was changed.", where) from exc
        except ValidationError as exc:
            reason = exc.errors()[0]["msg"]
            where = f"Edit {number} ({edit.op})"
            raise UserError(f"{reason}.", "Nothing was changed.", where) from exc
    problems = result.problems()
    if problems:
        raise UserError(" ".join(problems), "Nothing was changed.")
    return result
