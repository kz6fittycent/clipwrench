"""Thumbnails with a look: display fonts, colors, glow, tilt, and a livelier picture."""

import io
import math
import unicodedata
from typing import Annotated, Any, Literal

from pydantic import Field, GetJsonSchemaHandler
from pydantic_core import CoreSchema

from clipwrench.core import titles
from clipwrench.core.errors import UserError
from clipwrench.core.timeline import Model

Paint = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]
Paints = Annotated[list[Paint], Field(max_length=6)]
Amount = Annotated[float, Field(ge=0, le=1)]
RGB = tuple[int, int, int]
Face = Literal["anton", "bangers", "luckiest", "lilita", "righteous", "marker", "plain"]

FACES = {
    "anton": "Anton-Regular.ttf", "bangers": "Bangers-Regular.ttf",
    "luckiest": "LuckiestGuy-Regular.ttf", "lilita": "LilitaOne-Regular.ttf",
    "righteous": "Righteous-Regular.ttf", "marker": "PermanentMarker-Regular.ttf",
    "plain": titles.FONTS[0],
}  # fmt: skip


class Look(Model):
    """Colors are #rrggbb. Whatever is left out comes from the style."""

    style: Literal["bold", "comic", "party", "neon", "marker", "clean"] = "bold"
    font: Face | None = Field(default=None, description="heavy poster, comic, chunky cartoon, "
                              "round, retro, handwritten, plain")  # fmt: skip
    colors: Paints | None = Field(default=None, description="Of the letters; several blend")
    each: Literal["line", "word", "letter"] | None = Field(
        default=None, description="line blends colors downward; word and letter take turns"
    )
    accent: list[Annotated[str, Field(max_length=40)]] = Field(
        default=[], max_length=8, description="Words to show in accent_color"
    )
    accent_color: Paint | None = None
    outline: Paints | None = Field(default=None, description="One color; [] for none")
    shadow: Paints | None = Field(default=None, description="Hard shadow; [] for none")
    glow: Paints | None = Field(default=None, description="[] for none")
    banner: Paints | None = Field(default=None, description="Box behind the text; [] for none")
    border: Paints | None = Field(default=None, description="Around the picture; several blend")
    tilt: Annotated[float, Field(ge=-15, le=15)] | None = Field(
        default=None, description="Degrees; above 0 rises to the right"
    )
    size: Annotated[float, Field(ge=0.4, le=1.6)] = 1
    place: Literal["center", "top", "bottom", "left", "right", "top_left", "top_right",
                   "bottom_left"] = "center"  # fmt: skip
    pop: Amount | None = Field(default=None, description="Stronger colors in the picture")
    dim: Amount | None = Field(default=None, description="Darker edges, so the text stands out")

    @classmethod
    def __get_pydantic_json_schema__(
        cls, core: CoreSchema, handler: GetJsonSchemaHandler
    ) -> dict[str, Any]:
        """Colors are checked, but not each described: that would be the same text ten times."""
        schema = super().__get_pydantic_json_schema__(core, handler)
        for about in schema["properties"].values():
            about.pop("maxItems", None)
            for part in (about, about.get("items", {})):
                part.pop("pattern", None)
                part.pop("maxLength", None)
        return schema


STYLES: dict[str, dict[str, Any]] = {
    "bold": {"font": "anton", "colors": ["#ffffff"], "accent_color": "#ffd60a",
             "outline": ["#000000"], "shadow": ["#000000"], "pop": 0.5, "dim": 0.4},
    "comic": {"font": "bangers", "colors": ["#fff04a", "#ff8a00"], "accent_color": "#ffffff",
              "outline": ["#1b1035"], "shadow": ["#e6005c"], "tilt": 5, "pop": 0.7, "dim": 0.3},
    "party": {"font": "luckiest", "colors": ["#ff4b4b", "#ffd60a", "#3ddc63", "#38c6ff", "#ff6bd6"],
              "each": "letter", "accent_color": "#ffffff", "outline": ["#20104a"],
              "shadow": ["#20104a"], "tilt": 3, "pop": 0.8, "dim": 0.3,
              "border": ["#ff4b4b", "#ffd60a", "#3ddc63", "#38c6ff", "#ff6bd6"]},
    "neon": {"font": "righteous", "colors": ["#fff2fb"], "accent_color": "#7df9ff",
             "outline": ["#ff2fa8"], "glow": ["#ff2fa8"], "pop": 0.4, "dim": 0.9},
    "marker": {"font": "marker", "colors": ["#1a1a1a"], "accent_color": "#d3122a",
               "banner": ["#ffe14a"], "tilt": 3, "pop": 0.3, "dim": 0.2},
    "clean": {"font": "plain", "colors": ["#ffffff"], "accent_color": "#ffd60a",
              "outline": ["#000000"], "pop": 0, "dim": 0},
}  # fmt: skip


def settled(look: Look) -> Look:
    """The style, with what was asked for on top."""
    asked = look.model_dump(exclude_none=True)
    whole = Look.model_validate({"each": "line", "tilt": 0, **STYLES[look.style], **asked})
    if not whole.colors:
        raise UserError("The letters need a color.", "Give one or more in colors.")
    return whole


def _rgb(paint: str) -> RGB:
    return int(paint[1:3], 16), int(paint[3:5], 16), int(paint[5:7], 16)


def _blend(paints: list[str], width: int, height: int, across: bool) -> Any:
    """A smooth run of colors, downward or across."""
    from PIL import Image

    long = max(width if across else height, 1)
    steps = Image.new("RGB", (long, 1))
    line = []
    for at in range(long):
        spot = at / max(long - 1, 1) * (len(paints) - 1)
        first = min(int(spot), max(len(paints) - 2, 0))
        a, b = _rgb(paints[first]), _rgb(paints[min(first + 1, len(paints) - 1)])
        line.append(tuple(round(p + (q - p) * (spot - first)) for p, q in zip(a, b, strict=True)))
    steps.putdata(line)
    return (steps if across else steps.rotate(-90, expand=True)).resize((width, height))


def _bare(word: str) -> str:
    return "".join(c for c in word if unicodedata.category(c)[0] in "LNM").casefold()


class _Line:
    """The masks of one line: its letters, its letters with their edge, and its emoji."""

    def __init__(self, text: str, face: str, size: int, look: Look, turn: int) -> None:
        from PIL import Image, ImageDraw

        edge = max(round(size * 0.07), 1) if look.outline else 0
        pad, parts, width = edge + round(size * 0.3), [], 0.0
        ends = [0.0]  # where each character ends, for coloring
        for name, piece in titles.runs(text, (face, *titles.FONTS)):
            font = titles._font(name, size)
            assert font is not None  # noqa: S101
            scale = size * 1.1 / titles.EMOJI_SIZE if name == titles.EMOJI else 1.0
            parts.append((name, piece, font, scale, width))
            ends += [width + font.getlength(piece[: n + 1]) * scale for n in range(len(piece))]
            width += font.getlength(piece) * scale
        shape = (math.ceil(width) + 2 * pad, round(size * 2.2))
        self.fill, self.edge = Image.new("L", shape), Image.new("L", shape)
        self.emoji = Image.new("RGBA", shape)
        fill, around, base = ImageDraw.Draw(self.fill), ImageDraw.Draw(self.edge), size * 1.5
        for name, piece, font, scale, at in parts:
            where = (pad + at, base)
            if name == titles.EMOJI:
                box = font.getbbox(piece)
                tile = Image.new("RGBA", (round(box[2]) + 4, round(box[3]) + 4))
                ImageDraw.Draw(tile).text((0, 0), piece, font=font, embedded_color=True)
                tile = tile.resize((max(round(tile.width * scale), 1),
                                    max(round(tile.height * scale), 1)))  # fmt: skip
                spot = round(where[0]), max(round(base - tile.height * 0.86), 0)
                self.emoji.alpha_composite(tile, spot)
                self.edge.paste(255, spot, tile.getchannel("A"))
            else:
                fill.text(where, piece, font=font, anchor="ls", fill=255)
                around.text(where, piece, font=font, anchor="ls", fill=255, stroke_width=edge)
        box = self.edge.getbbox() or (0, 0, *shape)
        self.paint = Image.new("RGB", shape)
        inks = self._color(text, ends, pad, box, look, turn)
        self._ink(parts, inks, pad, base)
        self.fill, self.edge = self.fill.crop(box), self.edge.crop(box)
        self.emoji, self.paint = self.emoji.crop(box), self.paint.crop(box)
        self.width, self.height = self.edge.size

    def _color(self, text: str, ends: list[float], pad: int, box: tuple[int, int, int, int],
               look: Look, turn: int) -> list[str]:  # fmt: skip
        """Color the line in upright strips, and return the color of each character."""
        inks = [""] * len(text)
        colors, (width, height) = look.colors or ["#ffffff"], self.paint.size
        if look.each == "line":
            blend = _blend(colors, width, box[3] - box[1], across=False)
            self.paint.paste(blend, (0, box[1]))
        accents = {_bare(word) for phrase in look.accent for word in phrase.split()} - {""}
        strong = next((d for c in text if (d := unicodedata.bidirectional(c)) in ("L", "R", "AL")),
                      "L")  # fmt: skip

        def cover(first: int, last: int, paint: str) -> None:
            if strong == "L":
                inks[first:last] = [paint] * (last - first)
            a, b = pad + ends[first], pad + ends[last]
            if strong != "L":
                a, b = width - b, width - a
            self.paint.paste(_rgb(paint), (round(a), 0, max(round(b), round(a) + 1), height))

        at = 0
        for word in text.split(" "):
            if word:
                if look.each == "word":
                    cover(at, at + len(word), colors[turn % len(colors)])
                    turn += 1
                elif look.each == "letter":
                    spot = at
                    for cluster in titles._clusters(word):
                        cover(spot, spot + len(cluster), colors[turn % len(colors)])
                        spot, turn = spot + len(cluster), turn + 1
                if _bare(word) in accents and look.accent_color:
                    cover(at, at + len(word), look.accent_color)
            at += len(word) + 1
        self.turn = turn
        return inks

    def _ink(self, parts: list[Any], inks: list[str], pad: int, base: float) -> None:
        """Slanted and tightly set letters lean out of their strip: color those by their shape."""
        from PIL import ImageDraw

        draw, at = ImageDraw.Draw(self.paint), 0
        for name, piece, font, _, start in parts:
            spot = 0
            for cluster in titles._clusters(piece):
                end = spot + len(cluster)
                if name != titles.EMOJI and (ink := inks[at + spot]):
                    # Measured from its end, so that kerning is included.
                    x = pad + start + font.getlength(piece[:end]) - font.getlength(cluster)
                    draw.text((x, base), cluster, font=font, anchor="ls", fill=_rgb(ink),
                              stroke_width=1, stroke_fill=_rgb(ink))  # fmt: skip
                spot = end
            at += len(piece)


def _set(rows: list[str], face: str, size: int, look: Look) -> list[_Line]:
    made: list[_Line] = []
    for row in rows:
        made.append(_Line(row, face, size, look, made[-1].turn if made else 0))
    return made


def _wrap(rows: list[str], face: str, size: int, look: Look, room: float) -> list[str]:
    result = []
    for row in rows:
        result.append("")
        words: list[str] = []
        for word in row.split():
            if words and not _bare(word):
                words[-1] += f" {word}"  # an emoji or a dash alone on a line looks lost
            else:
                words.append(word)
        for word in words:
            longer = f"{result[-1]} {word}".strip()
            if result[-1] and _Line(longer, face, size, look, 0).width > room:
                result.append(word)
            else:
                result[-1] = longer
    return result


def _around(size: int, look: Look) -> tuple[int, int]:
    """Room for the shadow, and for the banner on each side."""
    return round(size * 0.07) if look.shadow else 0, round(size * 0.22) if look.banner else 0


def _extent(made: list[_Line], size: int, look: Look) -> tuple[int, int]:
    extra, inner = _around(size, look)
    high = sum(m.height for m in made) + round(size * 0.1) * (len(made) - 1)
    return max(m.width for m in made) + extra + 2 * inner, high + extra + 2 * inner


def _block(lines: list[str], look: Look, width: int, height: int) -> tuple[Any, int]:
    """The finished text, tilted, as large as its place allows; and how far its glow reaches."""
    from PIL import Image, ImageFilter

    face, short = FACES[look.font or "plain"], min(width, height)
    half = look.place not in ("center", "top", "bottom") and width >= height
    room, tall = width * (0.56 if half else 0.9), height * (0.8 if half else 0.62)
    lean = math.radians(abs(look.tilt or 0))
    rows = [" ".join(line.split()) for line in lines]

    def fit(wrap: bool) -> tuple[int, list[_Line]] | None:
        """The largest letters that fit. A poster has at most three lines."""
        size = round(short * 0.3 * look.size)
        while size >= short * 0.07:
            extra, inner = _around(size, look)
            use = _wrap(rows, face, size, look, room - extra - 2 * inner) if wrap else rows
            if len(use) <= 3:
                made = _set(use, face, size, look)
                wide, high = _extent(made, size, look)
                if (wide * math.cos(lean) + high * math.sin(lean) <= room
                        and high * math.cos(lean) + wide * math.sin(lean) <= tall):  # fmt: skip
                    return size, made
            size = round(size * 0.93)
        return None

    kept, wrapped = fit(False), fit(True)
    if not (kept or wrapped):
        raise UserError("There is too much text for a thumbnail.", "Use up to 4 words a line.")
    # The lines were chosen by someone: break them only if that makes the text much larger.
    better = wrapped and (not kept or wrapped[0] > kept[0] * 1.35)
    size, made = (wrapped if better else kept) or (0, [])
    (extra, inner), gap = _around(size, look), round(size * 0.1)
    wide, high = _extent(made, size, look)

    reach = round(size * 0.45) if look.glow else 2
    shape = (wide + 2 * reach, high + 2 * reach)
    fill, edge = Image.new("L", shape), Image.new("L", shape)
    paint, emoji = Image.new("RGB", shape), Image.new("RGBA", shape)
    y = reach + inner
    for one in made:
        free = wide - 2 * inner - extra - one.width
        side = 0 if look.place.endswith("left") else free if look.place.endswith("right") else (
            free // 2)  # fmt: skip
        spot = (reach + inner + side, y)
        for whole, part in ((fill, one.fill), (edge, one.edge), (paint, one.paint)):
            whole.paste(part, spot)
        emoji.alpha_composite(one.emoji, spot)
        y += one.height + gap

    art = Image.new("RGBA", shape)

    def lay(color: str, mask: Any) -> None:
        layer = Image.new("RGBA", shape, (*_rgb(color), 255))
        layer.putalpha(mask)
        art.alpha_composite(layer)

    if look.banner:
        box = Image.new("L", shape)
        box.paste(255, (reach, reach, reach + wide, reach + high))
        lay(look.banner[0], box)
    if look.glow:
        for blur, strength in ((0.16, 1.5), (0.06, 1.3)):
            soft = edge.filter(ImageFilter.GaussianBlur(size * blur))
            lay(look.glow[0], soft.point(lambda v, s=strength: min(round(v * s), 255)))
    if look.shadow:
        solid = Image.new("L", shape)
        for step in range(1, extra + 1):  # drawn as a solid side of the letters
            solid.paste(255, (step, step), edge)
        lay(look.shadow[0], solid)
    if look.outline:
        lay(look.outline[0], edge)
    letters = paint.convert("RGBA")
    letters.putalpha(fill)
    art.alpha_composite(letters)
    art.alpha_composite(emoji)
    if look.tilt:
        art = art.rotate(look.tilt, Image.Resampling.BICUBIC, expand=True)
    return art, reach


def _spot(place: str, art: Any, reach: int, width: int, height: int) -> tuple[int, int]:
    margin = round(min(width, height) * 0.05) - reach
    x, y = (width - art.width) // 2, (height - art.height) // 2
    if place.endswith("left"):
        x = margin
    elif place.endswith("right"):
        x = width - art.width - margin
    if place.startswith("top"):
        y = margin
    elif place.startswith("bottom"):
        y = height - art.height - margin
    return x, y


def poster(picture: bytes, lines: list[str], look: Look) -> bytes:
    """A still with its text, as a JPEG."""
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

    look = settled(look)
    image = Image.open(io.BytesIO(picture)).convert("RGB")
    width, height = image.size
    if look.pop:
        image = ImageEnhance.Color(image).enhance(1 + 0.9 * look.pop)
        image = ImageEnhance.Contrast(image).enhance(1 + 0.25 * look.pop)
        image = image.filter(ImageFilter.UnsharpMask(2, round(60 * look.pop), 2))
    if look.dim:
        # Pillow's radial gradient is 0 in the middle and 255 at the edge.
        far = Image.radial_gradient("L").resize((width, height))
        far = far.point(lambda v: round(min(v * 1.1, 255) * 0.85 * (look.dim or 0)))
        image.paste((0, 0, 0), (0, 0), far)
    if look.border:
        thick = round(min(width, height) * 0.022)
        ring = Image.new("L", image.size)
        ImageDraw.Draw(ring).rectangle((0, 0, width - 1, height - 1), outline=255, width=thick)
        image.paste(_blend(look.border, width, height, across=True), (0, 0), ring)
    if lines:
        art, reach = _block(lines, look, width, height)
        x, y = _spot(look.place, art, reach, width, height)
        image.paste(art, (x, y), art)
    data = io.BytesIO()
    image.save(data, "JPEG", quality=92, subsampling=0)
    return data.getvalue()
