"""Draws titles as transparent pictures.

ffmpeg's own text filter needs quoting, ignores letters its font lacks, and draws boxes for line
breaks. Here the text never meets a filter: every line is laid out, measured and drawn by us.
"""

import hashlib
import io
import os
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from clipwrench.core.errors import UserError
from clipwrench.core.timeline import Title

if TYPE_CHECKING:
    from PIL.ImageFont import FreeTypeFont

WHITE, SPOKEN = (255, 255, 255), (255, 214, 10)
LOOK = 3  # raise when the drawing changes, so cached pieces are made again
_ROOTS = (
    Path(os.environ.get("SNAP", "/nonexistent")) / "usr/share/fonts",
    Path("/usr/share/fonts"),
    Path(__file__).parents[1] / "fonts",  # ours, for thumbnails
)
EMOJI = "truetype/noto/NotoColorEmoji.ttf"
EMOJI_SIZE = 109  # the only size this font has
FONTS = (
    "truetype/noto/NotoSans-Bold.ttf",
    "truetype/dejavu/DejaVuSans-Bold.ttf",
    *(f"truetype/noto/NotoSans{script}-Bold.ttf" for script in
      ("Arabic", "Hebrew", "Devanagari", "Bengali", "Tamil", "Thai", "Georgian", "Armenian")),
    "opentype/noto/NotoSansCJK-Bold.ttc",
    "truetype/noto/NotoSansSymbols2-Regular.ttf",
)  # fmt: skip
# Share of the picture's shorter side, and how much of the width text may use.
STYLES = {"title": (0.115, 0.045, 0.86), "lower_third": (0.058, 0.032, 0.6),
          "corner": (0.045, 0.028, 0.4)}  # fmt: skip


@dataclass(frozen=True)
class Drawn:
    png: bytes
    x: int
    y: int
    width: int
    height: int

    @property
    def name(self) -> str:
        return f"title-{hashlib.sha256(self.png).hexdigest()[:24]}.png"


def _path(name: str) -> Path | None:
    return next((root / name for root in _ROOTS if (root / name).is_file()), None)


@lru_cache(maxsize=64)
def _font(name: str, size: int) -> "FreeTypeFont | None":
    from PIL import ImageFont

    path = _path(name)
    if path is None:
        return None
    return ImageFont.truetype(str(path), EMOJI_SIZE if name == EMOJI else size)


@lru_cache(maxsize=4096)
def _has(name: str, letter: str) -> bool:
    """Does the font draw this letter, or only its 'missing' box?"""
    if unicodedata.category(letter) in ("Cc", "Zl", "Zp", "Co", "Cn"):
        return False
    font = _font(name, 40)
    if font is None:
        return False
    drawn, missing = font.getmask(letter), font.getmask("\U0010fffe")
    return (drawn.size, bytes(drawn)) != (missing.size, bytes(missing))


def _clusters(text: str) -> list[str]:
    """Letters with the marks, skin tones and joiners that belong to them."""
    found: list[str] = []
    for letter in text:
        joins = unicodedata.combining(letter) or unicodedata.category(letter) in ("Mn", "Mc", "Me")
        joins = joins or letter in "\u200d\ufe0f\ufe0e" or "\U0001f3fb" <= letter <= "\U0001f3ff"
        flag = "\U0001f1e6" <= letter <= "\U0001f1ff" and found and len(found[-1]) == 1
        flag = flag and "\U0001f1e6" <= found[-1] <= "\U0001f1ff"
        if found and (joins or flag or found[-1].endswith("\u200d")):
            found[-1] += letter
        else:
            found.append(letter)
    return found


def _emoji(cluster: str) -> bool:
    return "\ufe0f" in cluster or (cluster[0] >= "\U0001f000" and _has(EMOJI, cluster[0]))


def runs(text: str, fonts: tuple[str, ...] = FONTS) -> list[tuple[str, str]]:
    """Split a line into stretches that one font can draw."""
    result: list[tuple[str, str]] = []
    for cluster in _clusters(text):
        if _emoji(cluster) and _has(EMOJI, cluster[0]):
            font = EMOJI
        elif unicodedata.category(cluster[0]) == "Zs" and result:
            font = result[-1][0]
        else:
            # A display font takes back over as soon as it can.
            likely = [f for f, _ in result[-1:] if f != EMOJI and fonts is FONTS]
            font = next((f for f in (*likely, *fonts) if _has(f, cluster[0])), "")
            if not font:
                name = unicodedata.name(cluster[0], hex(ord(cluster[0])))
                raise UserError(f"No font here can draw '{cluster}' ({name.lower()}).",
                                "Leave it out of the title.")  # fmt: skip
        if result and result[-1][0] == font:
            result[-1] = (font, result[-1][1] + cluster)
        else:
            result.append((font, cluster))
    # Spaces between two fonts are drawn on their own: an emoji font's space is far too wide, and
    # right-to-left text would put it on the wrong side.
    spaced: list[tuple[str, str]] = []
    for number, (font, piece) in enumerate(result):
        bare = piece.rstrip()
        if number + 1 < len(result) and bare and bare != piece:
            spaced += [(font, bare), (FONTS[0], " " * (len(piece) - len(bare)))]
        else:
            spaced.append((font, piece))
    strong = next((d for c in text if (d := unicodedata.bidirectional(c)) in ("L", "R", "AL")), "L")
    return spaced if strong == "L" else spaced[::-1]


@lru_cache(maxsize=512)
def _line_picture(text: str, size: int, color: tuple[int, int, int] = WHITE) -> Any:
    """One line: white letters with a soft dark edge, on nothing."""
    from PIL import Image, ImageDraw

    edge = max(round(size * 0.05), 1)
    parts, width = [], 0.0
    for name, piece in runs(text):
        font = _font(name, size)
        assert font is not None  # noqa: S101
        scale = size * 1.1 / EMOJI_SIZE if name == EMOJI else 1.0
        length = font.getlength(piece) * scale
        parts.append((name, piece, font, scale, width))
        width += length
    height = round(size * 1.45)
    picture = Image.new("RGBA", (round(width) + 4 * edge, height), (0, 0, 0, 0))
    baseline = round(size * 1.08)
    draw = ImageDraw.Draw(picture)
    for name, piece, font, scale, at in parts:
        x = 2 * edge + round(at)
        if name == EMOJI:
            box = font.getbbox(piece)
            tile = Image.new("RGBA", (round(box[2]) + 4, round(box[3]) + 4), (0, 0, 0, 0))
            ImageDraw.Draw(tile).text((0, 0), piece, font=font, embedded_color=True)
            tile = tile.resize((max(round(tile.width * scale), 1),
                                max(round(tile.height * scale), 1)))  # fmt: skip
            picture.alpha_composite(tile, (x, max(baseline - round(tile.height * 0.86), 0)))
        else:
            draw.text((x, baseline), piece, font=font, anchor="ls", fill=(*color, 255),
                      stroke_width=edge, stroke_fill=(0, 0, 0, 200))  # fmt: skip
    return picture


def _wrap(text: str, size: int, room: int) -> list[str]:
    words, lines = text.split(), [""]
    for word in words:
        longer = f"{lines[-1]} {word}".strip()
        if lines[-1] and _line_picture(longer, size).width > room:
            lines.append(word)
        else:
            lines[-1] = longer
    return lines


def draw(title: Title, width: int, height: int) -> Drawn:
    """Fit the text inside the safe area: shrink a little, then wrap, and refuse if it can't be."""
    from PIL import Image

    largest, smallest, share = STYLES[title.style]
    short, room = min(width, height), round(width * share)
    tall = round(height * (0.7 if title.style == "title" else 0.35))
    size = max(round(short * largest), 8)
    while True:
        pictures = [_line_picture(line, size) for line in title.lines]
        if any(p.width > room for p in pictures):
            wrapped = [part for line in title.lines for part in _wrap(line, size, room)]
            if len(wrapped) <= 4:
                pictures = [_line_picture(line, size) for line in wrapped]
        fits = max(p.width for p in pictures) <= room and sum(p.height for p in pictures) <= tall
        if fits:
            break
        size = round(size * 0.93) if size > 12 else size - 1
        if size < max(short * smallest, 6):
            raise UserError(f"The title '{' / '.join(title.lines)[:60]}' is too long to read.",
                            "Use fewer words, or split it into two titles.")  # fmt: skip
    gap = -round(size * 0.12)
    block = Image.new("RGBA", (max(p.width for p in pictures),
                               sum(p.height for p in pictures) + gap * (len(pictures) - 1)),
                      (0, 0, 0, 0))  # fmt: skip
    y = 0
    for picture in pictures:
        x = (block.width - picture.width) // 2 if title.style == "title" else 0
        block.alpha_composite(picture, (x, y))
        y += picture.height + gap
    margin = round(short * 0.06)
    if height > width:
        # Short-video apps cover the lower third and the very top, and write along the right.
        top_edge = round(height * 0.16)
        middle = max(round(height * 0.36 - block.height / 2), top_edge)
        places = {"title": ((width - block.width) // 2, middle),
                  "lower_third": (margin, top_edge), "corner": (margin, top_edge)}  # fmt: skip
    else:
        places = {
            "title": ((width - block.width) // 2, (height - block.height) // 2),
            "lower_third": (margin, height - block.height - margin * 2),
            "corner": (margin, margin),
        }
    left, top = places[title.style]
    data = io.BytesIO()
    block.save(data, "PNG")
    # Even positions keep the color planes of the video aligned.
    return Drawn(data.getvalue(), left // 2 * 2, top // 2 * 2, block.width, block.height)


def drawable(text: str) -> str:
    """The letters we have a font for: a transcript may hold anything."""
    try:
        runs(text)
    except UserError:
        return "".join(c for c in text if c == " " or any(_has(f, c) for f in FONTS))
    return text


@dataclass(frozen=True)
class Band:
    """The part of the picture where captions go. Every caption picture has this size."""

    x: int
    y: int
    width: int
    height: int
    letters: int  # their size


def caption_band(width: int, height: int, place: str) -> Band:
    short, tall = min(width, height), height > width
    size = max(round(short * (0.085 if tall else 0.055)), 8)
    line = round(size * 1.45)
    wide = round(width * (0.7 if tall else 0.74)) // 2 * 2
    # A tall video keeps clear of what short-video apps draw over it: the lower 35 percent and
    # the right edge. A wide one has room to move up while a name is shown in the lower third.
    lowest = round(height * (0.65 if tall else 0.94))
    room = 2 * line if tall or place != "auto" else round(height * 0.94) - round(height * 0.52)
    top = {"auto": lowest - room, "middle": (height - room) // 2,
           "high": round(height * (0.16 if tall else 0.06))}[place]  # fmt: skip
    return Band((width - wide) // 4 * 2, top // 2 * 2, wide, room // 2 * 2, size)


def _measure(word: str, size: int) -> float:
    total = 0.0
    for name, piece in runs(word):
        font = _font(name, size)
        assert font is not None  # noqa: S101
        total += font.getlength(piece) * (size * 1.1 / EMOJI_SIZE if name == EMOJI else 1.0)
    return total


def draw_caption(words: tuple[str, ...], active: int | None, band: Band, lifted: bool) -> bytes:
    """A few words on one or two lines, the one being said in color."""
    from PIL import Image

    picture = Image.new("RGBA", (band.width, band.height), (0, 0, 0, 0))
    size, rows = band.letters, [list(range(len(words)))] if words else []
    while words:
        lengths = [_measure(w, size) for w in words]
        gap, spare = size * 0.28, 4 * max(round(size * 0.05), 1)

        def wide(row: list[int], lengths: list[float] = lengths, gap: float = gap) -> float:
            return sum(lengths[i] for i in row) + gap * (len(row) - 1)

        whole = list(range(len(words)))
        rows = [whole]
        if wide(whole) > band.width - spare and len(words) > 1:
            splits = [(whole[:n], whole[n:]) for n in range(1, len(words))]
            rows = list(min(splits, key=lambda pair: max(wide(pair[0]), wide(pair[1]))))
        if max(wide(row) for row in rows) <= band.width - spare or size <= 8:
            break
        size = max(round(size * 0.92), 8)
    line, edge = round(size * 1.3), max(round(size * 0.05), 1)
    letters = "".join(words)
    strong = next((d for c in letters if (d := unicodedata.bidirectional(c)) in ("L", "R", "AL")),
                  "L")  # fmt: skip
    top = 0 if lifted else band.height - line * len(rows) - round(size * 0.15)
    for number, row in enumerate(rows):
        x = (band.width - wide(row)) / 2
        for i in row if strong == "L" else row[::-1]:
            art = _line_picture(words[i], size, SPOKEN if i == active else WHITE)
            place = max(round(x) - 2 * edge, 0), max(top + number * line, 0)
            picture.alpha_composite(art, place)
            x += lengths[i] + gap
    data = io.BytesIO()
    picture.save(data, "PNG", compress_level=1)
    return data.getvalue()
