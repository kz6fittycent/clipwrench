"""Captions as one input for ffmpeg: a list of pictures with the time each is shown."""

import hashlib
from dataclasses import dataclass
from functools import lru_cache

from clipwrench.core.captions import Shown
from clipwrench.core.timeline import Timeline
from clipwrench.core.titles import LOOK, Band, caption_band, draw_caption, drawable


@dataclass(frozen=True)
class Strip:
    name: str  # of the list
    text: str
    pictures: dict[str, Shown | None]
    band: Band


@lru_cache(maxsize=256)
def picture(shown: Shown | None, band: Band) -> bytes:
    if shown is None:
        return draw_caption((), None, band, False)
    words = tuple(drawable(w) for w in shown.words)
    return draw_caption(words, shown.active, band, shown.lifted)


def _name(shown: Shown | None, band: Band) -> str:
    what = (LOOK, band, (shown.words, shown.active, shown.lifted) if shown else None)
    return f"caption-{hashlib.sha256(repr(what).encode()).hexdigest()[:24]}.png"


def strip(timeline: Timeline, index: int, captions: list[Shown], begin: int = 0) -> Strip | None:
    """What one clip shows. `begin` is where this timeline starts in the one that the captions
    were worked out for."""
    if timeline.captions is None:
        return None
    fmt = timeline.format
    first = timeline.starts()[index] + begin
    last = first + timeline.video[index].frames
    here = [c for c in captions if c.start < last and c.end > first]
    if not here:
        return None
    band = caption_band(fmt.width, fmt.height, timeline.captions.place)
    pictures: dict[str, Shown | None] = {}
    rate = f"{fmt.rate.numerator}/{fmt.rate.denominator}"
    lines, at = ["ffconcat version 1.0"], first

    def add(shown: Shown | None, until: int) -> None:
        nonlocal at
        name = _name(shown, band)
        pictures[name] = shown
        # From the start of the clip each time, so that rounding can't add up.
        a, b = (round((n - first) / fmt.rate, 6) for n in (at, until))
        # Without its own rate a picture runs on a 25 Hz clock, and changes come a frame late.
        lines.extend((f"file {name}", f"option framerate {rate}", f"duration {float(b - a):.6f}"))
        at = until

    for shown in here:
        if shown.start > at:
            add(None, shown.start)
        add(shown, min(shown.end, last))
    if at < last:
        add(None, last)
    text = "\n".join(lines) + "\n"
    name = f"captions-{hashlib.sha256(text.encode()).hexdigest()[:24]}.txt"
    return Strip(name, text, pictures, band)
