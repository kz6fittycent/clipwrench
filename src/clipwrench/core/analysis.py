"""Analysis results: cached per file content, made by the worker, read by everyone else."""

import json
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from clipwrench.core import jobs
from clipwrench.core.errors import UserError
from clipwrench.core.project import Project
from clipwrench.core.timeline import Format, Media, Pacing, Timeline

if TYPE_CHECKING:
    import numpy as np

Kind = Literal["sound", "scenes", "transcript", "vocals"]
VERSIONS: dict[Kind, int] = {"sound": 1, "scenes": 1, "transcript": 2, "vocals": 2}
STEP = 0.005  # seconds per loudness level
FILLERS = frozenset("um umm uh uhh uhm er erm ah hmm mm mhm".split())
CLEAN_PAUSE = 0.1  # seconds of quiet that make a boundary safe to cut
LEAD_IN, LEAD_OUT = 0.12, 0.15  # air left around speech when a pause is long


@dataclass(frozen=True)
class Pace:
    """How readily speech is cut. Only `mid_sentence` seconds of silence break a sentence."""

    mid_sentence: float
    lead_in: float
    lead_out: float


PACES: dict[Pacing, Pace] = {
    "relaxed": Pace(3.0, 0.25, 0.4),  # people pause to think; that is not the end of a thought
    "brisk": Pace(0.6, 0.18, 0.25),
    "tight": Pace(CLEAN_PAUSE, LEAD_IN, LEAD_OUT),
}
LONG_RUN = 30.0  # seconds; speech this long without a break is split at its best pause anyway
DANGLING = frozenset("a an and as at because but if in of or so that the to with".split())


def cache_file(project: Project, media: Media, kind: Kind, variant: str = "") -> Path:
    suffix = ".npy" if variant == "levels" else ".json"
    name = f"{media.fingerprint}-{kind}{VERSIONS[kind]}{'-' + variant if variant else ''}{suffix}"
    return project.work / "analysis" / name


def read(project: Project, media: Media, kind: Kind, variant: str = "") -> dict[str, Any] | None:
    path = cache_file(project, media, kind, variant)
    if not path.exists():
        return None
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def request(project: Project, media_id: str, kind: Kind, variant: str = "") -> str:
    """Ask the worker for a result. Returns the job ID, joining one already under way."""
    params = {"project": project.id, "media": media_id, "variant": variant}
    return jobs.submit(kind, params, project.id)


# Where speech can be cut


@dataclass(frozen=True)
class Word:
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class Phrase:
    """Words between two pauses. `start` and `out` are frames, ready to be a clip's in and out."""

    start: int
    out: int
    clean_in: bool
    clean_out: bool
    words: tuple[Word, ...]

    @property
    def text(self) -> str:
        return " ".join(word.text for word in self.words)


class Levels:
    """Loudness every 5 ms, and what counts as quiet in this recording."""

    def __init__(self, db: "np.ndarray[Any, Any]") -> None:
        import numpy as np

        self.db = db
        floor, speech = np.percentile(db, 10), np.percentile(db, 90)
        self.contrast = float(speech - floor)
        self.limit = float(floor + 0.35 * (speech - floor))
        self.quiet = db < self.limit

    @classmethod
    def load(cls, path: Path) -> "Levels":
        import numpy as np

        return cls(np.load(path, allow_pickle=False).astype(np.float32) / 100)

    def pause(self, after: float, before: float) -> tuple[float, float]:
        """The longest quiet stretch between two moments, in seconds."""
        first, last = max(int(after / STEP), 0), min(int(before / STEP), len(self.quiet))
        best, at = (first, first), first
        while at < last:
            end = at
            while end < last and self.quiet[end]:
                end += 1
            if end - at > best[1] - best[0]:
                best = (at, end)
            at = end + 1
        return best[0] * STEP, best[1] * STEP

    def quiet_spans(self, minimum: float) -> list[tuple[float, float]]:
        import numpy as np

        edges = np.flatnonzero(np.diff(np.concatenate([[0], self.quiet.astype(np.int8), [0]])))
        return [(float(a) * STEP, float(b) * STEP)
                for a, b in zip(edges[::2], edges[1::2], strict=True)
                if (b - a) * STEP >= minimum]  # fmt: skip


def ends_sentence(text: str) -> bool:
    bare = text.rstrip("\"')\u201d\u2019")
    return bare.endswith((".", "?", "!", "\u3002", "\uff1f", "\uff01")) and not bare.endswith("..")


def _breaks(words: list[Word], pauses: list[tuple[float, float]], pace: Pace) -> list[int]:
    """The words after which speech is split."""
    lengths = [b - a for a, b in pauses]
    chosen = [n for n, length in enumerate(lengths)
              if length >= pace.mid_sentence
              or (length >= CLEAN_PAUSE and ends_sentence(words[n].text))]  # fmt: skip

    def worth(n: int) -> float:
        dangles = words[n].text.lower().strip(".,?!") in DANGLING
        return lengths[n] * (0.2 if dangles else 1.0) + 0.001 * (words[n + 1].start - words[n].end)

    def split(first: int, last: int) -> None:
        begin, end = words[first].start, words[last].end
        if end - begin <= LONG_RUN:
            return
        middle = [n for n in range(first, last)
                  if words[n].end - begin > 5 and end - words[n + 1].start > 5]  # fmt: skip
        if middle:
            best = max(middle, key=worth)
            chosen.append(best)
            split(first, best)
            split(best + 1, last)

    edges = [-1, *chosen, len(words) - 1]
    for before, after in pairwise(edges):
        split(before + 1, after)
    return sorted(chosen)


def phrases(
    words: list[Word], levels: Levels, fmt: Format, total: int, pacing: Pacing = "relaxed"
) -> list[Phrase]:
    """Split speech where it is safe to cut, as readily as the pacing says.

    A break always needs a real pause. Below `tight` it also needs the end of a sentence, or a
    silence so long that the speaker clearly stopped.
    """
    if not words:
        return []
    pace = PACES[pacing]
    rate = float(fmt.rate)
    result: list[Phrase] = []

    def close(first: int, last: int, start: int, clean_in: bool, out: int, clean: bool) -> None:
        out = min(max(out, start + 1), total)
        group = tuple(words[first : last + 1])
        result.append(Phrase(min(start, out - 1), out, clean_in, clean, group))

    # With no pause to measure at the very start or end, keep the whole word and say so,
    # unless the file itself begins or ends there.
    opening = words[0]
    a, b = levels.pause(opening.start - 1.0, (opening.start + opening.end) / 2)
    clean_in = b - a >= CLEAN_PAUSE
    start = max(int((max(b - pace.lead_in, a) if clean_in else opening.start) * rate), 0)
    clean_in = clean_in or opening.start < CLEAN_PAUSE
    pauses = [levels.pause((left.start + left.end) / 2, (right.start + right.end) / 2)
              for left, right in pairwise(words)]  # fmt: skip
    first = 0
    for index in _breaks(words, pauses, pace):
        a, b = pauses[index]
        clean = b - a >= CLEAN_PAUSE
        if clean:
            middle = (a + b) / 2
            out = round(min(middle, a + pace.lead_out) * rate)
            following = round(max(middle, b - pace.lead_in) * rate)
        else:
            out = following = round((words[index].end + words[index + 1].start) / 2 * rate)
        close(first, index, start, clean_in, out, clean)
        first, start, clean_in = index + 1, following, clean
    last = words[-1]
    a, b = levels.pause((last.start + last.end) / 2, last.end + 1.0)
    clean = b - a >= CLEAN_PAUSE
    out = round((min(a + pace.lead_out, b) if clean else last.end) * rate)
    clean = clean or total / rate - last.end < CLEAN_PAUSE
    close(first, len(words) - 1, start, clean_in, out, clean)
    return result


def cut_off(words: list[Word], first: float, last: float, pacing: Pacing) -> tuple[bool, bool]:
    """Does a clip from `first` to `last` seconds start, or stop, in the middle of a sentence?"""
    inside = [n for n, w in enumerate(words) if first <= (w.start + w.end) / 2 < last]
    if not inside or pacing == "tight":
        return False, False

    def broken(left: int) -> bool:
        if not 0 <= left < len(words) - 1 or ends_sentence(words[left].text):
            return False
        return words[left + 1].start - words[left].end < PACES[pacing].mid_sentence

    return broken(inside[0] - 1), broken(inside[-1])


def unexplained_sounds(words: list[Word], levels: Levels) -> list[tuple[float, float]]:
    """Loud gaps between words: often an 'um' that the recognizer silently dropped."""
    found = []
    for left, right in pairwise(words):
        if not 0.25 < right.start - left.end < 2.0:
            continue
        a, b = int(left.end / STEP), int(right.start / STEP)
        loud = (~levels.quiet[a:b]).nonzero()[0]
        if len(loud) * STEP > 0.2:
            found.append((left.end + float(loud[0]) * STEP, left.end + float(loud[-1] + 1) * STEP))
    return found


def heard(project: Project, timeline: Timeline) -> dict[str, list[Word]]:
    """The words of every clip on the timeline that was transcribed, in any language."""
    found = {}
    for media_id in {clip.media for clip in timeline.video}:
        pattern = cache_file(project, timeline.media[media_id], "transcript", "*").name
        files = sorted((project.work / "analysis").glob(pattern))
        if files:
            data = json.loads(files[0].read_text(encoding="utf-8"))
            found[media_id] = [Word(*word) for word in data["words"]]
    return found


def load_speech(project: Project, media: Media, language: str) -> tuple[list[Word], Levels]:
    data = read(project, media, "transcript", language)
    if data is None:
        raise UserError(f"{media.path} has no transcript yet.", "Call transcribe first.")
    levels = Levels.load(cache_file(project, media, "sound", "levels"))
    return [Word(*word) for word in data["words"]], levels
