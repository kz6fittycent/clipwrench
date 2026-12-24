"""How the sound of two clips blends under a dissolve, without letting in words that were cut."""

from dataclasses import dataclass

from clipwrench.core import analysis
from clipwrench.core.analysis import STEP, Levels, Word
from clipwrench.core.project import Project
from clipwrench.core.timeline import Timeline

NEAR = 2.0  # seconds; a sound this close to speech may be part of it
LOUD = 0.04  # seconds of sound that could be the start of a word


@dataclass(frozen=True)
class Blend:
    """Timeline frames at the start of a clip that dissolves in."""

    after: int = 0  # the clip before is still heard, fading out
    rise: int = 0  # this clip fades in


@dataclass(frozen=True)
class _Heard:
    words: list[Word]
    levels: Levels | None
    margin: float  # how far a word may lie from its written time


def _heard(project: Project, timeline: Timeline, media_id: str) -> _Heard | None:
    """None means nobody knows whether someone speaks in it."""
    media = timeline.media[media_id]
    if not media.has_audio:
        return _Heard([], None, 0)
    pattern = analysis.cache_file(project, media, "transcript", "*").name
    files = sorted((project.work / "analysis").glob(pattern))
    if not files:
        return None
    language = files[0].stem.rpartition("-")[2]
    data = analysis.read(project, media, "transcript", language) or {}
    words, levels = analysis.load_speech(project, media, language)
    return _Heard(words, levels if words else None, 0.05 if data.get("aligned") else 0.3)


def _room_after(heard: _Heard, out: float) -> float:
    """Seconds after a cut before the next word, or anything that may belong to one."""
    ahead = [w.start for w in heard.words if w.end > out]
    room = max(min(ahead) - heard.margin - out, 0) if ahead else float("inf")
    levels = heard.levels
    if levels and levels.contrast >= 10 and any(
        w.start - NEAR < out < w.end + NEAR for w in heard.words
    ):  # fmt: skip
        first, need, run = int(out / STEP), round(LOUD / STEP), 0
        for at in range(first, min(first + round(min(room, 30) / STEP), len(levels.quiet))):
            run = 0 if levels.quiet[at] else run + 1
            if run == need:
                return min(room, (at + 1 - need - first) * STEP)
    return room


def _room_before(heard: _Heard, start: float) -> float:
    """Seconds from the start of a clip to its first word."""
    ahead = [w.start for w in heard.words if w.end > start]
    return max(min(ahead) - heard.margin - start, 0) if ahead else float("inf")


def blends(project: Project, timeline: Timeline) -> tuple[dict[int, Blend], list[int]]:
    """How each dissolve sounds, by clip, and the clips where the sound has to cut over because
    a clip was not transcribed: then nobody can say if a word would slip in."""
    found: dict[int, Blend] = {}
    unknown: list[int] = []
    fmt, known = timeline.format, dict[str, _Heard | None]()
    for index, clip in enumerate(timeline.video):
        before = timeline.previous(index)
        if not clip.dissolve or before is None:
            continue
        if before.sound_fade_out is not None or clip.sound_fade_in is not None or before.fade_out:
            continue  # someone decided how these two sound
        if before.media == clip.media and before.out == clip.start_in and before.rate == clip.rate:
            continue  # it simply carries on, and would be heard twice
        for media_id in (before.media, clip.media):
            if media_id not in known:
                known[media_id] = _heard(project, timeline, media_id)
        old, new = known[before.media], known[clip.media]
        if old is None or new is None:
            unknown.append(index)
            continue
        first = min(_room_before(new, float(clip.start_in / fmt.rate)), 3600)
        rise = min(clip.dissolve, int(first * fmt.rate / clip.rate))
        if timeline.media[before.media].has_audio:
            room = min(_room_after(old, float(before.out / fmt.rate)), 3600)
            left = timeline.media[before.media].frames(fmt) - before.out
            after = min(clip.dissolve, int(min(room * fmt.rate, left) / before.rate))
            # Never a hole: this clip only fades in while the other is still heard.
            found[index] = Blend(after, min(rise, after))
        else:
            found[index] = Blend(0, rise)
    return found, unknown
