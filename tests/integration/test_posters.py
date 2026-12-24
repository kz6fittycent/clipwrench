"""Thumbnails with a look, judged by their pixels."""

import io
import json
from pathlib import Path

import anyio
import numpy as np
import pytest
from PIL import Image

from clipwrench.core import posters, titles
from clipwrench.core.errors import UserError
from clipwrench.core.posters import Look, poster
from tests.client import connect, look, refused
from tests.integration.test_effects import insert, picture, project_with
from tests.integration.test_render import edit

PLAIN = {"pop": 0, "dim": 0, "border": []}  # leaves the picture itself alone


def gray(width: int = 1280, height: int = 720) -> bytes:
    data = io.BytesIO()
    Image.new("RGB", (width, height), (128, 128, 128)).save(data, "JPEG", quality=95)
    return data.getvalue()


def drawn(lines: list[str], shape: tuple[int, int] = (1280, 720), **how: object) -> np.ndarray:
    made = poster(gray(*shape), lines, Look.model_validate(how))
    return np.asarray(Image.open(io.BytesIO(made)).convert("RGB")).astype(int)


def near(pixels: np.ndarray, paint: str, by: int = 40) -> np.ndarray:
    want = [int(paint[n : n + 2], 16) for n in (1, 3, 5)]
    return (np.abs(pixels - want) < by).all(axis=2)


def changed(pixels: np.ndarray) -> tuple[int, int, int, int]:
    rows, columns = np.nonzero((np.abs(pixels - 128) > 25).any(axis=2))
    return columns.min(), rows.min(), columns.max(), rows.max()


@pytest.mark.parametrize("shape", [(1280, 720), (720, 1280)])
@pytest.mark.parametrize("style", posters.STYLES)
def test_every_style_is_large_and_stays_inside(style: str, shape: tuple[int, int]) -> None:
    for place in ("center", "top_left", "bottom", "right"):
        pixels = drawn(["New Fuel Tank", "It fits! 🔥"], shape, style=style, place=place, **PLAIN)
        left, top, right, bottom = changed(pixels)
        assert left > 3 and top > 3 and right < shape[0] - 4 and bottom < shape[1] - 4, place
        assert right - left > shape[0] * 0.3


def test_asked_for_colors_are_used() -> None:
    how = {"style": "comic", "colors": ["#ffe600"], "outline": ["#d10000"], "shadow": [], **PLAIN}
    pixels = drawn(["FIXED"], **how)
    assert near(pixels, "#ffe600").sum() > 10_000 and near(pixels, "#d10000").sum() > 5_000
    assert not near(pixels, "#e6005c", 25).any()  # the style's own shadow


def test_letters_take_turns_and_an_accent_stands_out() -> None:
    colors = ["#ff0000", "#00ff00", "#0000ff"]
    how = {"style": "clean", "outline": [], "colors": colors, **PLAIN}
    pixels = drawn(["HHH"], each="letter", **how)
    middles = [np.nonzero(near(pixels, c, 60))[1].mean() for c in colors]
    assert middles == sorted(middles) and middles[2] - middles[0] > 100
    pixels = drawn(["one TWO"], accent=["two!"], accent_color="#ffff00", **{
        **how, "colors": ["#0000ff"]})  # fmt: skip
    accent, rest = (np.nonzero(near(pixels, c, 60))[1] for c in ("#ffff00", "#0000ff"))
    assert accent.min() > rest.max()


@pytest.mark.parametrize("font", ["bangers", "luckiest", "marker"])
def test_colors_do_not_spill_onto_the_next_letter(font: str) -> None:
    """Letters lean over each other: the tip of a red '!' was once orange."""
    how = {"style": "clean", "font": font, "outline": [], **PLAIN}
    pixels = drawn(["LEAK!"], colors=["#0000ff"], accent=["leak"], accent_color="#ff0000", **how)
    assert near(pixels, "#ff0000").sum() > 10_000 and near(pixels, "#0000ff", 90).sum() == 0
    colors = ["#ff0000", "#00ff00"]
    pixels = drawn(["TA"], each="letter", colors=colors, **how)
    whole = [near(pixels, c, 60).sum() for c in colors]
    alone = [near(drawn([x], colors=[c], size=0.6, **how), c, 60).sum()
             for x, c in zip("TA", colors, strict=True)]  # fmt: skip
    assert whole[0] / whole[1] == pytest.approx(alone[0] / alone[1], rel=0.06)


def test_an_accent_in_hebrew_colors_the_right_word() -> None:
    how = {"style": "clean", "outline": [], "colors": ["#0000ff"], **PLAIN}
    pixels = drawn(["שלום עולם"], accent=["שלום"], accent_color="#ffff00", **how)
    first, second = (np.nonzero(near(pixels, c, 60))[1] for c in ("#ffff00", "#0000ff"))
    assert first.min() > second.max()  # the first word is on the right


def test_the_border_and_the_picture() -> None:
    pixels = drawn([], style="clean", border=["#ff0000", "#0000ff"])
    assert near(pixels[2:3, 2:3], "#ff0000").all() and near(pixels[-3:-2, -3:-2], "#0000ff").all()
    assert np.abs(pixels[100:600, 100:1100] - 128).max() < 4
    dark = drawn([], style="clean", dim=1)
    assert dark[5, 5].mean() < 60 and dark[360, 640].mean() > 120


def test_every_font_is_there_and_others_fill_its_gaps() -> None:
    for name, file in posters.FACES.items():
        path = titles._path(file)
        assert path is not None, name
        if path.parent.name == "fonts" and path.parent.parent.name == "clipwrench":
            stem = file.partition("-")[0]
            assert list(path.parent.glob(f"{stem}-OFL.txt")) or list(
                path.parent.glob(f"{stem}-LICENSE.txt")
            )
        found = titles.runs("Aя日 A", (file, *titles.FONTS))
        assert found[0][0] == found[-1][0] == file


def test_an_emoji_stays_with_its_word() -> None:
    whole = posters.settled(Look(style="comic"))
    rows = posters._wrap(["MY TRUCK 🔥"], posters.FACES["bangers"], 200, whole, 500)
    assert rows == ["MY", "TRUCK 🔥"]


def test_too_much_text_is_refused() -> None:
    with pytest.raises(UserError, match="too much text"):
        drawn(["word " * 16, "word " * 16])


def test_the_tool_makes_it_and_refuses_a_bad_color(home: Path) -> None:
    project = project_with(picture("testsrc2=s=640x360:r=30", home / "a.mp4", 4))
    edit(project, insert(0, 120))

    async def go() -> None:
        async with connect() as c:
            args = {"project": "test", "frame": 60, "lines": ["WOW"]}
            texts, plain = await look(c, "thumbnail_create", **args)
            how = {"style": "party", "tilt": -4, "colors": ["#ff0000", "#ffff00"]}
            texts, loud = await look(c, "thumbnail_create", look=how, file_name="loud", **args)
            file = project.folder / json.loads(texts[0])["file"]
            assert file.name == "loud.jpg" and file.read_bytes() == loud[0] != plain[0]
            assert Image.open(file).size == Image.open(io.BytesIO(plain[0])).size
            for bad in ({"colors": ["red; rm"]}, {"font": "../x"}, {"sparkle": 1}):
                await refused(c, "thumbnail_create", look=bad, **args)

    anyio.run(go)
