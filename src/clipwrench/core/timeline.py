"""The timeline document. Every position is an integer frame at the project rate."""

from fractions import Fraction
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from clipwrench.core.errors import UserError

SCHEMA_VERSION = 1
Frame = Annotated[int, Field(ge=0, strict=True)]
Pacing = Literal["relaxed", "brisk", "tight"]
Gain = Annotated[float, Field(ge=-60, le=24)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, serialize_by_alias=True)


class Format(Model):
    width: Annotated[int, Field(ge=16, le=8192, multiple_of=2)] = 1920
    height: Annotated[int, Field(ge=16, le=8192, multiple_of=2)] = 1080
    fps: tuple[Annotated[int, Field(gt=0)], Annotated[int, Field(gt=0)]] = (30, 1)
    audio_rate: Annotated[int, Field(ge=44100, le=96000)] = 48000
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


class Clip(Span):
    """A clip on the main track. Clips play in list order with no gaps."""


class Music(Span):
    start: Frame = Field(description="Timeline frame where it begins")
    fade_in: Frame = 0
    fade_out: Frame = 0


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
    markers: list[Marker] = []
    history: History = History()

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
                return index, self.video[index].start_in + frame - start
        raise UserError(f"Frame {frame} is not on the timeline.", f"It has {self.frames} frames.")

    def slice(self, first: int, last: int) -> "Timeline":
        """The part between two frames, as its own timeline."""
        part = self.model_copy(deep=True, update={"video": [], "music": [], "markers": []})
        for clip, start in zip(self.video, self.starts(), strict=True):
            a, b = max(first - start, 0), min(last - start, clip.frames)
            if a < b:
                span = {"start_in": clip.start_in + a, "out": clip.start_in + b}
                part.video.append(clip.model_copy(update=span))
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
        ids = [span.id for _, span in spans]
        if len(ids) != len(set(ids)):
            found.append("Two items share an ID. Give each clip and music item its own.")
        return found


def json_schema() -> dict[str, Any]:
    return Timeline.model_json_schema(by_alias=True)
