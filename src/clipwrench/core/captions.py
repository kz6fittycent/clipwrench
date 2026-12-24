"""Captions and chapters, from what is said in the finished video."""

import re
from dataclasses import dataclass

from clipwrench.core.analysis import Word, ends_sentence
from clipwrench.core.timeline import Timeline

LINE = 42  # characters; two lines at most
LONGEST, GAP = 6.0, 0.8  # seconds


@dataclass(frozen=True)
class Cue:
    start: float
    end: float
    lines: tuple[str, ...]


def spoken(timeline: Timeline, words: dict[str, list[Word]]) -> list[Word]:
    """Every word heard in the video, on the video's own clock."""
    rate = float(timeline.format.rate)
    found = []
    for clip, at in zip(timeline.video, timeline.starts(), strict=True):
        first, begin, end = clip.source_frame(0) / rate, at / rate, (at + clip.frames) / rate
        for word in words.get(clip.media, []):
            a, b = ((t - first) / float(clip.rate) + begin for t in (word.start, word.end))
            if begin <= (a + b) / 2 < end:
                found.append(Word(max(a, begin), min(b, end), word.text))
    return found


def _lines(text: str) -> tuple[str, ...]:
    if len(text) <= LINE:
        return (text,)
    spaces = [m.start() for m in re.finditer(" ", text)]
    good = [s for s in spaces if s <= LINE and len(text) - s - 1 <= LINE]
    if not good:
        return (text,)
    middle = min(good, key=lambda s: abs(s - len(text) / 2))
    return text[:middle], text[middle + 1 :]


def cues(words: list[Word]) -> list[Cue]:
    groups: list[list[Word]] = []
    for word in words:
        now = groups[-1] if groups else []
        text = " ".join(w.text for w in [*now, word])
        fits = len(text) <= LINE or len(_lines(text)) == 2
        if (not now or not fits or word.end - now[0].start > LONGEST
                or word.start - now[-1].end > GAP
                or (ends_sentence(now[-1].text) and len(text) > LINE // 2)):  # fmt: skip
            groups.append([word])
        else:
            now.append(word)
    result = []
    for number, group in enumerate(groups):
        start, end = group[0].start, group[-1].end
        later = groups[number + 1][0].start if number + 1 < len(groups) else end + 1
        end = max(end, min(start + 1.0, later), min(end + 0.3, later))  # long enough to read
        result.append(Cue(start, min(end, later), _lines(" ".join(w.text for w in group))))
    return result


def _clock(seconds: float, mark: str) -> str:
    ms = round(seconds * 1000)
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02}{mark}{ms % 1000:03}"


def srt(found: list[Cue]) -> str:
    return "\n".join(
        f"{n}\n{_clock(c.start, ',')} --> {_clock(c.end, ',')}\n" + "\n".join(c.lines) + "\n"
        for n, c in enumerate(found, 1)
    )


def vtt(found: list[Cue]) -> str:
    def safe(line: str) -> str:
        return line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    return "WEBVTT\n\n" + "\n".join(
        f"{_clock(c.start, '.')} --> {_clock(c.end, '.')}\n" + "\n".join(map(safe, c.lines)) + "\n"
        for c in found
    )


def chapters(timeline: Timeline) -> tuple[str, list[str]]:
    """The list to paste into a YouTube description, from the timeline's markers."""
    rate = float(timeline.format.rate)
    marks = sorted((round(m.frame / rate), m.label) for m in timeline.markers)
    problems = []
    if not marks or marks[0][0] != 0:
        problems.append("The first chapter must be at frame 0.")
    if len(marks) < 3:
        problems.append("YouTube needs at least three chapters.")
    ends = [*(m[0] for m in marks[1:]), round(timeline.frames / rate)]
    if any(end - at < 10 for (at, _), end in zip(marks, ends, strict=True)):
        problems.append("YouTube needs every chapter to last 10 seconds or more.")
    lines = []
    for at, label in marks:
        hours = f"{at // 3600}:{at // 60 % 60:02}" if at >= 3600 else f"{at // 60}"
        lines.append(f"{hours}:{at % 60:02} {' '.join(label.split())}")
    return "\n".join(lines), problems
