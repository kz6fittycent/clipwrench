"""Captions and chapters, from what is said in the finished video."""

import re
from dataclasses import dataclass

from clipwrench.core.analysis import Word, ends_sentence, heard
from clipwrench.core.project import Project
from clipwrench.core.timeline import Fix, Timeline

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


# In the picture: a few words at a time, in step with the voice.


@dataclass(frozen=True)
class Shown:
    start: int  # timeline frames
    end: int
    words: tuple[str, ...]
    active: int | None  # the word being said
    lifted: bool  # out of the way of a name in the lower third


def _bare(word: str) -> str:
    return re.sub(r"^\W+|\W+$", "", word).lower()


def corrected(words: list[Word], fixes: list[Fix]) -> list[Word]:
    """Put in the right words where the recognizer misheard, at the same moment."""
    for fix in fixes:
        wanted = [b for w in fix.heard.split() if (b := _bare(w))]
        if not wanted:
            continue
        result: list[Word] = []
        at = 0
        while at < len(words):
            part = words[at : at + len(wanted)]
            if [_bare(w.text) for w in part] != wanted:
                result.append(words[at])
                at += 1
                continue
            new = fix.show.split()
            ending = re.search(r"[.,?!]+$", part[-1].text)
            if new and ending and not re.search(r"[.,?!]$", new[-1]):
                new[-1] += ending[0]
            start, step = part[0].start, (part[-1].end - part[0].start) / max(len(new), 1)
            result += [Word(start + n * step, start + (n + 1) * step, text)
                       for n, text in enumerate(new)]  # fmt: skip
            at += len(wanted)
        words = result
    return words


def _spread(phrase: list[Word], most: int, letters: int) -> list[list[Word]]:
    """Divide a phrase evenly, so that its last word isn't left on its own."""
    best: list[tuple[float, int]] = [(0.0, 0)]  # cost of the words so far, start of the last group
    for end in range(1, len(phrase) + 1):
        options = []
        for start in range(max(end - most, 0), end):
            text = " ".join(w.text for w in phrase[start:end])
            if len(text) > letters and end - start > 1:
                continue
            cost = (max(letters - len(text), 0) / letters) ** 2 + 0.05
            if end - start == 1 and len(phrase) > 1:
                cost += 0.5
            if end < len(phrase) and text[-1] in ",;:":
                cost -= 0.8  # a natural place to break
            options.append((best[start][0] + cost, start))
        best.append(min(options))
    groups, end = [], len(phrase)
    while end:
        start = best[end][1]
        groups.append(phrase[start:end])
        end = start
    return groups[::-1]


def on_screen(project: Project, timeline: Timeline) -> list[Shown]:
    """Every caption picture of the whole timeline. Work it out before slicing, so that a part
    shows the same words together as the finished video."""
    style = timeline.captions
    if style is None:
        return []
    words = corrected(spoken(timeline, heard(project, timeline)), style.fixes)
    words = [w for w in words if _bare(w.text)]
    tall = timeline.format.height > timeline.format.width
    most, letters = (4, 20) if tall else (8, 40)
    rate = float(timeline.format.rate)
    phrases: list[list[Word]] = []
    for word in words:
        last_one = phrases[-1][-1] if phrases else None
        if (last_one is None or word.start - last_one.end > 0.5
                or ends_sentence(last_one.text)):  # fmt: skip
            phrases.append([word])
        else:
            phrases[-1].append(word)
    groups = [group for phrase in phrases for group in _spread(phrase, most, letters)]
    names = [(t.start, t.start + t.frames) for t in timeline.titles if t.style == "lower_third"]
    found: list[Shown] = []
    for number, group in enumerate(groups):
        end = group[-1].end + 0.3
        if number + 1 < len(groups) and groups[number + 1][0].start < end + 0.2:
            end = groups[number + 1][0].start  # no flicker between two captions
        last = min(round(end * rate), timeline.frames)
        text = tuple(w.text.upper() if style.upper else w.text for w in group)
        first = round(group[0].start * rate)
        lifted = not tall and style.place == "auto" and any(
            a < last and first < b for a, b in names)  # fmt: skip
        begins = [round(w.start * rate) for w in group] if style.highlight else [first]
        for i, (a, b) in enumerate(zip(begins, [*begins[1:], last], strict=True)):
            a = max(a, found[-1].end if found else 0)
            if a < b:
                found.append(Shown(a, b, text, i if style.highlight else None, lifted))
    return found


def unheard(project: Project, timeline: Timeline) -> list[str]:
    """Clips with sound that captions can't show, because nobody listened to them yet."""
    known = heard(project, timeline)
    return sorted({timeline.media[c.media].path for c in timeline.video
                   if timeline.media[c.media].has_audio and c.media not in known})  # fmt: skip
