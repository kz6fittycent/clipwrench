"""The timeline document. Every position is an integer frame at the project rate."""

from fractions import Fraction
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, GetJsonSchemaHandler, model_validator
from pydantic_core import CoreSchema

from clipwrench.core.errors import UserError

SCHEMA_VERSION = 1
Frame = Annotated[int, Field(ge=0, strict=True)]
Share = Annotated[float, Field(ge=0, le=1)]
Pacing = Literal["relaxed", "brisk", "tight"]
Gain = Annotated[float, Field(ge=-60, le=24)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, serialize_by_alias=True)

    @classmethod
    def __get_pydantic_json_schema__(
        cls, core: CoreSchema, handler: GetJsonSchemaHandler
    ) -> dict[str, Any]:
        """Optional fields without the words for null: an AI reads this all session long, and
        leaves out what it doesn't need. Null is still accepted."""
        schema = handler.resolve_ref_schema(handler(core))
        schema.pop("title", None)
        for about in schema.get("properties", {}).values():
            kinds = [k for k in about.get("anyOf", []) if k.get("type") != "null"]
            if len(kinds) == 1 and about.get("default", 0) is None:
                del about["anyOf"], about["default"]
                about.update({**kinds[0], **about})
        return schema


class Format(Model):
    width: Annotated[int, Field(ge=16, le=8192, multiple_of=2)] = 1920
    height: Annotated[int, Field(ge=16, le=8192, multiple_of=2)] = 1080
    fps: tuple[Annotated[int, Field(gt=0)], Annotated[int, Field(gt=0)]] = (30, 1)
    audio_rate: Annotated[int, Field(ge=44100, le=96000)] = 48000
    hdr: Literal["HLG", "PQ"] | None = Field(default=None, description="None makes an SDR video")
    auto: bool = Field(default=False, description="Adopt the format of the first video added")

    @property
    def rate(self) -> Fraction:
        return Fraction(*self.fps)

    def sample_at(self, frame: int) -> int:
        """Audio sample where a frame starts. Rounded from the timeline origin, so never drifts."""
        return round(frame * self.audio_rate / self.rate)


class Media(Model):
    path: str = Field(description="Relative to the project folder")
    fingerprint: str
    duration_us: Annotated[int, Field(gt=0)]
    has_video: bool
    has_audio: bool
    hdr: Literal["HLG", "PQ"] | None = None
    size: tuple[int, int] = (0, 0)

    def frames(self, fmt: Format) -> int:
        """Whole project frames available. 20 us forgives rounding in the container."""
        return int((self.duration_us + 20) * fmt.rate / 1_000_000)


class Span(Model):
    """A piece of source media: `in` is included, `out` is not."""

    id: str
    media: str
    start_in: Frame = Field(alias="in")
    out: Annotated[int, Field(gt=0, strict=True)]
    gain_db: Gain = 0.0

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.out <= self.start_in:
            raise ValueError(f"out ({self.out}) must be after in ({self.start_in})")
        return self

    @property
    def frames(self) -> int:
        return self.out - self.start_in


class Zoom(Model):
    """Fill the frame with part of the picture."""

    scale: Annotated[float, Field(ge=1, le=8, description="1 shows everything, 2 half as much")]
    x: Share = Field(default=0.5, description="Center of the view, 0 left to 1 right")
    y: Share = Field(default=0.5, description="Center of the view, 0 top to 1 bottom")
    fill: bool = Field(default=False, description="Cut the edges off instead of adding bars")


def filling(zoom: Zoom | None, media: Media | None, fmt: Format) -> Zoom | None:
    """A wide clip in a tall or square video fills it, instead of floating between bars."""
    if media is None or not all(media.size):
        return zoom
    if media.size[0] * fmt.height <= media.size[1] * fmt.width or fmt.width > fmt.height:
        return zoom
    return (zoom or Zoom(scale=1)).model_copy(update={"fill": True})


class Color(Model):
    brightness: Annotated[float, Field(ge=-0.5, le=0.5)] = 0.0
    contrast: Annotated[float, Field(ge=0.5, le=2)] = 1.0
    saturation: Annotated[float, Field(ge=0, le=3)] = 1.0
    kelvin: Annotated[int, Field(ge=2000, le=12000, description="Under 6500 is warmer")] = 6500


class Blur(Model):
    """Hide something, following it as it moves. The box is where it is at source frame `at`."""

    at: Frame
    x: Share = Field(description="Left edge, as a share of the picture's width")
    y: Share = Field(description="Top edge, as a share of the picture's height")
    w: Annotated[float, Field(gt=0, le=1)]
    h: Annotated[float, Field(gt=0, le=1)]
    follow: bool = True
    first: Frame | None = None  # source frames; the whole clip if left out
    last: Frame | None = None


class Clip(Span):
    """A clip on the main track. Clips play in list order with no gaps."""

    speed: tuple[Annotated[int, Field(gt=0, le=100)], Annotated[int, Field(gt=0, le=100)]] = (1, 1)
    zoom: Zoom | None = None
    color: Color | None = None
    stabilize: bool = False
    blur: list[Blur] = []
    fade_in: Frame = 0
    fade_out: Frame = 0
    # The sound fades with the picture unless it has its own length here.
    sound_fade_in: Frame | None = None
    sound_fade_out: Frame | None = None
    dissolve: Frame = Field(default=0, description="Frames of blending from the clip before")
    # Only used by slice(): how much of the clip is outside the part being looked at.
    lead: Frame = 0
    tail: Frame = 0

    @property
    def rate(self) -> Fraction:
        return Fraction(*self.speed)

    @property
    def sound_in(self) -> int:
        return self.fade_in if self.sound_fade_in is None else self.sound_fade_in

    @property
    def sound_out(self) -> int:
        return self.fade_out if self.sound_fade_out is None else self.sound_fade_out

    @property
    def whole(self) -> int:
        """Timeline frames the full clip lasts."""
        return max(int((self.out - self.start_in) / self.rate), 1)

    @property
    def frames(self) -> int:
        return self.whole - self.lead - self.tail

    def source_frame(self, frame: int) -> int:
        """The source frame shown `frame` frames after this clip appears."""
        return min(self.start_in + int((self.lead + frame) * self.rate), self.out - 1)


class Music(Span):
    start: Frame = Field(description="Timeline frame where it begins")
    fade_in: Frame = 0
    fade_out: Frame = 0
    duck_db: Annotated[float, Field(ge=0, le=40)] = 0.0


Line = Annotated[str, Field(min_length=1, max_length=90, pattern=r"^[^\x00-\x1f\x7f]*$")]


class Title(Model):
    id: str
    start: Frame = Field(description="Timeline frame where it appears")
    frames: Annotated[int, Field(gt=0)]
    lines: Annotated[list[Line], Field(min_length=1, max_length=4)]
    style: Literal["title", "lower_third", "corner"] = "title"
    fade: Frame = Field(default=0, description="Frames to fade in and out")
    lead: Frame = 0
    tail: Frame = 0


class Fix(Model):
    heard: Annotated[str, Field(min_length=1, max_length=80, description="As transcribed")]
    show: Annotated[str, Field(max_length=80, pattern=r"^[^\x00-\x1f\x7f]*$")]


class Captions(Model):
    """What is said, written in the picture a few words at a time."""

    highlight: bool = Field(default=True, description="Color the word being said")
    place: Literal["auto", "middle", "high"] = Field(
        default="auto", description="auto keeps clear of the buttons in short-video apps"
    )
    upper: bool = Field(default=False, description="ALL CAPITALS")
    fixes: Annotated[list[Fix], Field(max_length=100)] = Field(
        default=[], description="Corrections of misheard words; an empty show leaves them out"
    )


class Marker(Model):
    frame: Frame
    label: Annotated[str, Field(min_length=1, max_length=200)]


class History(Model):
    undo: list[int] = []
    redo: list[int] = []
    snapshots: dict[str, int] = {}


class Timeline(Model):
    schema_version: Annotated[int, Field(alias="schema", ge=1, le=SCHEMA_VERSION)] = SCHEMA_VERSION
    name: str
    revision: Annotated[int, Field(ge=1)] = 1
    next_id: int = 1
    format: Format = Format(auto=True)
    pacing: Pacing = Field(default="relaxed", description="How readily speech is cut")
    media: dict[str, Media] = {}
    video: list[Clip] = []
    music: list[Music] = []
    titles: list[Title] = []
    captions: Captions | None = Field(default=None, description="Speech shown in the picture")
    loudness: Annotated[float, Field(ge=-30, le=-9)] | None = Field(
        default=-15.0, description="LUFS that speech is brought to; none leaves levels alone"
    )
    markers: list[Marker] = []
    history: History = History()
    before: Clip | None = Field(default=None, exclude=True)

    @property
    def frames(self) -> int:
        return sum(clip.frames for clip in self.video)

    def starts(self) -> list[int]:
        """Timeline frame where each clip begins."""
        at, result = 0, []
        for clip in self.video:
            result.append(at)
            at += clip.frames
        return result

    def timecode(self, frame: int) -> str:
        seconds, rest = divmod(frame, self.format.rate)
        minutes, seconds = divmod(int(seconds), 60)
        return f"{minutes // 60}:{minutes % 60:02}:{seconds:02}+{int(rest)}f"

    def describe(self, index: int) -> str:
        """How a clip is named in messages: never by an internal number alone."""
        clip = self.video[index]
        path = self.media[clip.media].path if clip.media in self.media else "missing media"
        return f"Clip {index + 1} ({clip.id}, {path}) at {self.timecode(self.starts()[index])}"

    def locate(self, frame: int) -> tuple[int, int]:
        """The clip index and source frame shown at a timeline frame."""
        for index, start in enumerate(self.starts()):
            if start <= frame < start + self.video[index].frames:
                return index, self.video[index].source_frame(frame - start)
        raise UserError(f"Frame {frame} is not on the timeline.", f"It has {self.frames} frames.")

    def slice(self, first: int, last: int) -> "Timeline":
        """The part between two frames, as its own timeline."""
        part = self.model_copy(
            deep=True, update={"video": [], "music": [], "titles": [], "markers": []}
        )
        for clip, start in zip(self.video, self.starts(), strict=True):
            a, b = max(first - start, 0), min(last - start, clip.frames)
            if a < b:
                span = {"lead": clip.lead + a, "tail": clip.tail + clip.frames - b}
                part.video.append(clip.model_copy(update=span))
                # A dissolve still needs the clip before, which is no longer in the list.
                if len(part.video) == 1:
                    part.before = self._previous(clip)
        for title in self.titles:
            shown = title.frames - title.lead - title.tail
            a, b = max(first - title.start, 0), min(last - title.start, shown)
            if a < b:
                part.titles.append(title.model_copy(update={
                    "start": max(title.start - first, 0), "lead": title.lead + a,
                    "tail": title.tail + shown - b,
                }))  # fmt: skip
        for item in self.music:
            a, b = max(first - item.start, 0), min(last - item.start, item.frames)
            if a < b:
                part.music.append(item.model_copy(update={
                    "start_in": item.start_in + a, "out": item.start_in + b,
                    "start": max(item.start - first, 0),
                    "fade_in": min(max(item.fade_in - a, 0), b - a),
                    "fade_out": min(max(item.fade_out - (item.frames - b), 0),
                                    b - a - min(max(item.fade_in - a, 0), b - a)),
                }))  # fmt: skip
        return part

    def _previous(self, clip: Clip) -> Clip | None:
        index = self.video.index(clip)
        return self.video[index - 1] if index else self.before

    def previous(self, index: int) -> Clip | None:
        return self.video[index - 1] if index else self.before

    def problems(self) -> list[str]:
        """Everything that would stop this timeline from rendering, in plain words."""
        found: list[str] = []
        spans: list[tuple[str, Span]] = [(self.describe(i), c) for i, c in enumerate(self.video)]
        spans += [(f"Music {m.id} at {self.timecode(m.start)}", m) for m in self.music]
        for where, span in spans:
            media = self.media.get(span.media)
            if media is None:
                found.append(f"{where}: media '{span.media}' is not in the project. Add it first.")
                continue
            available = media.frames(self.format)
            if span.out > available:
                found.append(
                    f"{where}: ends at source frame {span.out}, but {media.path} has only "
                    f"{available}. Trim 'out' to {available} or less."
                )
            if isinstance(span, Clip) and not media.has_video:
                found.append(f"{where}: {media.path} has no picture. Add it as music instead.")
            if isinstance(span, Music) and not media.has_audio:
                found.append(f"{where}: {media.path} has no sound.")
        for item in self.music:
            if item.start >= self.frames > 0:
                found.append(f"Music {item.id} starts after the video ends. Move it earlier.")
            if item.fade_in + item.fade_out > item.frames:
                found.append(f"Music {item.id}: its fades are longer than the music. Shorten them.")
        for index, clip in enumerate(self.video):
            where = self.describe(index)
            longest = max(clip.fade_in + clip.fade_out, clip.sound_in + clip.sound_out,
                          clip.dissolve)  # fmt: skip
            if longest > clip.whole:
                found.append(f"{where}: its fades are longer than the clip. Shorten them.")
            if clip.dissolve and self.previous(index) is None:
                found.append(f"{where}: the first clip has nothing to dissolve from. Use fade_in.")
            if clip.color and self.format.hdr:
                found.append(f"{where}: color changes only work in SDR projects. Remove them.")
        for title in self.titles:
            name = f"Title {title.id} ({title.lines[0][:30]}) at {self.timecode(title.start)}"
            end = title.start + title.frames - title.lead - title.tail
            if end > self.frames > 0:
                found.append(f"{name}: goes on {end - self.frames} frames after the video ends.")
            if 2 * title.fade > title.frames:
                found.append(f"{name}: its fades are longer than the title. Shorten them.")
        ids = [span.id for _, span in spans] + [title.id for title in self.titles]
        if len(ids) != len(set(ids)):
            found.append("Two items share an ID. Give each clip and music item its own.")
        return found


def json_schema() -> dict[str, Any]:
    return Timeline.model_json_schema(by_alias=True)
