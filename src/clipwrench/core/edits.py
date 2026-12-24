"""Edit operations. A batch is applied to a copy: all of it works, or nothing changes."""

from collections.abc import Sequence
from fractions import Fraction
from typing import Annotated, Any, Literal

from pydantic import Field, ValidationError

from clipwrench.core.errors import UserError
from clipwrench.core.timeline import (
    Blur,
    Captions,
    Clip,
    Color,
    Frame,
    Gain,
    Line,
    Marker,
    Model,
    Music,
    Pacing,
    Share,
    Timeline,
    Title,
    Zoom,
    filling,
)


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
    id: str = Field(description="A clip, music or title ID")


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
    gain_db: Gain = Field(default=-20.0, description="Relative to the speech; 0 is as loud")
    fade_in: Frame = 0
    fade_out: Frame = 0
    duck_db: Annotated[float, Field(ge=0, le=40, description="Extra dB lower during speech")] = 0.0


class AddMarker(Model):
    op: Literal["add_marker"]
    frame: Frame
    label: Annotated[str, Field(min_length=1, max_length=200)]


class AdjustClip(Model):
    """Leave out what should stay as it is."""

    op: Literal["adjust_clip"]
    id: str
    speed: Annotated[float, Field(ge=0.1, le=20, description="2 is twice as fast")] | None = None
    zoom: Zoom | None = Field(default=None, description="scale 1 undoes it")
    color: Color | None = Field(default=None, description="{} undoes it")
    stabilize: bool | None = None
    fade_in: Frame | None = Field(default=None, description="Frames, from black and silence")
    fade_out: Frame | None = None
    sound_fade_in: Frame | None = Field(default=None, description="If the sound should differ")
    sound_fade_out: Frame | None = None
    dissolve: Frame | None = Field(default=None, description="Frames, from the clip before")


class BlurRegion(Model):
    """Hide a plate, face, address or screen. Shares of the source picture, 0 to 1."""

    op: Literal["blur_region"]
    id: str
    at: Frame = Field(description="Source frame where the box is right")
    x: Share
    y: Share
    w: Annotated[float, Field(gt=0, le=1)]
    h: Annotated[float, Field(gt=0, le=1)]
    follow: bool = Field(default=True, description="Follow it through the clip")
    first: Frame | None = Field(default=None, description="First source frame that shows it")
    last: Frame | None = None


class ClearBlur(Model):
    op: Literal["clear_blur"]
    id: str


class AddTitle(Model):
    op: Literal["add_title"]
    start: Frame = Field(description="Timeline frame")
    frames: Annotated[int, Field(gt=0, strict=True)]
    lines: Annotated[list[Line], Field(min_length=1, max_length=4)]
    style: Literal["title", "lower_third", "corner"] = "title"
    fade: Frame = Field(default=0, description="Frames to fade in and out")


class SetLoudness(Model):
    op: Literal["set_loudness"]
    lufs: Annotated[float, Field(ge=-30, le=-9)] | None = Field(
        description="Loudness of speech, normally -15; null leaves all levels as recorded"
    )


class SetDynamicRange(Model):
    op: Literal["set_dynamic_range"]
    hdr: Literal["HLG", "PQ"] | None = Field(description="null makes an SDR video")


class SetPacing(Model):
    op: Literal["set_pacing"]
    pacing: Pacing = Field(
        description="relaxed: whole sentences, pauses kept. brisk: also cuts at pauses over "
        "0.6 seconds. tight: cuts at every pause, for fast jump cuts"
    )


class ShowCaptions(Captions):
    """Write the speech in the picture. Replaces earlier caption settings."""

    op: Literal["show_captions"]


class HideCaptions(Model):
    op: Literal["hide_captions"]


def _once(schema: dict[str, Any]) -> None:
    """Each edit already says its `op`; this would only list them all a second time."""
    schema.pop("discriminator", None)


Edit = Annotated[
    InsertClip
    | TrimClip
    | SplitClip
    | MoveClip
    | Remove
    | SetGain
    | AddMusic
    | AddMarker
    | SetPacing
    | AdjustClip
    | BlurRegion
    | ClearBlur
    | AddTitle
    | SetLoudness
    | SetDynamicRange
    | ShowCaptions
    | HideCaptions,
    Field(discriminator="op", json_schema_extra=_once),
]


def _find(items: Sequence[Clip | Music | Title], item_id: str) -> int | None:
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
            clip = Clip.model_validate({**new, "out": edit.out, "gain_db": edit.gain_db})
            clip.zoom = filling(None, timeline.media.get(edit.media), timeline.format)
            video.insert(at, clip)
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
            middle = clip.start_in + int(edit.offset * clip.rate)
            new = {"id": _new_id(timeline, "c"), "start_in": middle, "fade_in": 0, "dissolve": 0,
                   "sound_fade_in": None}  # fmt: skip
            tail = clip.model_copy(update=new)
            head = {"out": middle, "fade_out": 0, "sound_fade_out": None}
            video[i : i + 1] = [clip.model_copy(update=head), tail]
        case MoveClip():
            clip = video.pop(_clip_index(timeline, edit.id))
            if edit.index > len(video):
                raise UserError(f"index {edit.index} is past the end.", f"Use 0 to {len(video)}.")
            video.insert(edit.index, clip)
        case Remove():
            music = _find(timeline.music, edit.id)
            title = _find(timeline.titles, edit.id)
            if music is not None:
                del timeline.music[music]
            elif title is not None:
                del timeline.titles[title]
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
        case AdjustClip():
            i = _clip_index(timeline, edit.id)
            fields = edit.model_dump(exclude={"op", "id"}, exclude_none=True)
            if edit.speed is not None:
                speed = Fraction(edit.speed).limit_denominator(100)
                if speed.numerator > 100:
                    speed = Fraction(round(edit.speed))
                fields["speed"] = (speed.numerator, speed.denominator)
            if edit.zoom and edit.zoom.scale == 1 and not edit.zoom.fill:
                fields["zoom"] = None
            if edit.color and edit.color == Color():
                fields["color"] = None
            video[i] = Clip.model_validate({**video[i].model_dump(), **fields})
        case BlurRegion():
            i = _clip_index(timeline, edit.id)
            if not video[i].start_in <= edit.at < video[i].out:
                raise UserError(
                    f"source frame {edit.at} is not in clip {edit.id}.",
                    f"Use {video[i].start_in} to {video[i].out - 1}.",
                )
            low = edit.at if edit.first is None else edit.first
            if not low <= edit.at <= (edit.at if edit.last is None else edit.last):
                raise UserError(
                    f"source frame {edit.at} is not between first and last.",
                    "Give the box for a frame in which it is blurred.",
                )
            video[i].blur.append(Blur.model_validate(edit.model_dump(exclude={"op", "id"})))
        case ClearBlur():
            video[_clip_index(timeline, edit.id)].blur = []
        case AddTitle():
            fields = edit.model_dump(exclude={"op"})
            timeline.titles.append(Title.model_validate({"id": _new_id(timeline, "t"), **fields}))
            timeline.titles.sort(key=lambda title: title.start)
        case SetLoudness():
            timeline.loudness = edit.lufs
        case SetDynamicRange():
            timeline.format.hdr = edit.hdr
        case ShowCaptions():
            timeline.captions = Captions.model_validate(edit.model_dump(exclude={"op"}))
        case HideCaptions():
            timeline.captions = None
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
