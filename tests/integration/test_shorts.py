"""Shorts: another edit of the same footage, tall, with the speech written in the picture."""

import io
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from clipwrench.core import analysis, captions, renders
from clipwrench.core.analysis import Word
from clipwrench.core.errors import UserError
from clipwrench.core.pictures import composed, frames
from clipwrench.core.project import Project
from clipwrench.core.timeline import Fix, Format
from clipwrench.worker.render import render
from tests.conftest import ffmpeg
from tests.integration.test_effects import insert, project_with
from tests.integration.test_render import edit

FPS = 30
SAID = "the old tank was leaking. so we put in a new one today.".split()
SAY = {"op": "show_captions"}


@pytest.fixture
def film(home: Path) -> Project:
    """Twelve seconds of dark blue, with a green stripe down the middle, and known words."""
    ffmpeg("-f", "lavfi", "-i", f"color=c=0x102040:s=640x360:r={FPS}", "-f", "lavfi", "-i",
           "sine=f=300:r=48000", "-t", "12", "-vf", "drawbox=x=300:w=40:h=ih:c=0x208040:t=fill",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", str(home / "film.mp4"))  # fmt: skip
    project = project_with(home / "film.mp4", fmt=Format(width=640, height=360, fps=(FPS, 1)))
    words = [[1 + 0.5 * n, 1.4 + 0.5 * n, w] for n, w in enumerate(SAID)]
    place = analysis.cache_file(project, project.timeline().media["m1"], "transcript", "en")
    place.parent.mkdir(parents=True, exist_ok=True)
    place.write_text(json.dumps({"language": "en", "aligned": True, "words": words}))
    return project


def rendered(project: Project, name: str, **options: object) -> np.ndarray:
    revision = project.timeline().revision
    made = render(project, revision, name, project.work / "log", lambda _: None, **options)
    fmt = project.timeline().format
    wide, tall = fmt.width, fmt.height
    if options.get("preview"):
        small = renders.shrunk(project.timeline()).format
        wide, tall = small.width, small.height
    raw = ffmpeg("-i", made["output"], "-f", "rawvideo", "-pix_fmt", "rgb24", "-")
    return np.frombuffer(raw, np.uint8).reshape(-1, tall, wide, 3).astype(int)


def yellow(frame: np.ndarray) -> np.ndarray:
    return (frame[..., 0] > 200) & (frame[..., 1] > 160) & (frame[..., 2] < 110)


def white(frame: np.ndarray) -> np.ndarray:
    return (frame > 215).all(-1)


@pytest.mark.parametrize("fps", [(30, 1), (30000, 1001), (60, 1)])
def test_the_spoken_word_lights_up_on_its_exact_frame(film: Project, fps: tuple[int, int]) -> None:
    short = film.add_edit("short", (360, 640), copy=False)
    timeline = short.timeline()
    timeline.format.fps = fps
    short._write(timeline)
    # Two clips, cut between "tank" and "was": the captions carry on over the cut.
    cut, end = round(2.4 * fps[0] / fps[1]), 8 * fps[0] // fps[1]
    edit(short, insert(0, cut), insert(cut, end), SAY)
    video = rendered(short, "short.mp4")
    assert len(video) == end
    lit = [np.argwhere(yellow(f)) for f in video]
    places = [tuple(p.mean(0) // 6) if len(p) > 30 else None for p in lit]
    begins = [round((1 + 0.5 * n) * fps[0] / fps[1]) for n in range(len(SAID))]
    begins = [n for n in begins if n < end]
    changes = [n for n in range(1, end) if places[n] != places[n - 1]]
    assert [n for n in begins if n not in changes] == []
    assert places[begins[0] - 1] is None and places[begins[0]] is not None


def test_captions_stay_where_apps_draw_no_buttons(film: Project) -> None:
    short = film.add_edit("short", (360, 640), copy=False)
    edit(short, insert(0, 240), SAY)
    video = rendered(short, "short.mp4")
    seen = np.argwhere(np.any([yellow(f) | white(f) for f in video[::10]], axis=0))
    assert len(seen) > 100
    assert seen[:, 0].min() > 0.15 * 640 and seen[:, 0].max() < 0.66 * 640
    assert seen[:, 1].min() > 0.1 * 360 and seen[:, 1].max() < 0.88 * 360


def test_a_part_shows_the_same_words_as_the_whole(film: Project) -> None:
    edit(film, insert(0, 240), SAY)
    whole = rendered(film, "whole.mp4", preview=True)
    part = rendered(film, "part.mp4", preview=True, span=(52, 110))
    for n in (0, 9, 30, 57):
        assert abs(whole[52 + n] - part[n]).mean() < 2
    still = frames([composed(film, film.timeline(), 80)], film.timeline().format.rate, True)[0]
    seen = np.asarray(Image.open(io.BytesIO(still)).convert("RGB"), int)
    assert abs(seen - whole[80]).mean() < 4


def test_misheard_words_are_corrected_in_place() -> None:
    heard = [Word(n, n + 0.8, w) for n, w in enumerate("I went to O 'Reilly's. um, yes".split())]
    fixes = [Fix(heard="o 'reilly's", show="O'Reilly's"), Fix(heard="um", show="")]
    fixed = captions.corrected(heard, fixes)
    assert [w.text for w in fixed] == ["I", "went", "to", "O'Reilly's.", "yes"]
    assert (fixed[3].start, fixed[3].end) == (3, pytest.approx(4.8))


def test_no_word_is_left_on_its_own() -> None:
    said = "I have seen a lot of people install them that way, and that is not right"
    words = [Word(n / 3, n / 3 + 0.3, w) for n, w in enumerate(said.split())]
    groups = captions._spread(words, 4, 20)
    assert [w for g in groups for w in g] == words
    assert all(2 <= len(g) <= 4 and len(" ".join(w.text for w in g)) <= 20 for g in groups)
    assert "way," in [g[-1].text for g in groups]  # breaks where the sentence does


def test_a_name_in_the_lower_third_is_not_covered(film: Project) -> None:
    name = {"op": "add_title", "start": 30, "frames": 60, "lines": ["Sam"], "style": "lower_third"}
    edit(film, insert(0, 240), SAY, name)
    shown = captions.on_screen(film, film.timeline())
    assert {c.lifted for c in shown if c.start < 85} == {True}
    assert {c.lifted for c in shown if c.start > 110} == {False}


def test_edits_share_footage_but_nothing_else(film: Project) -> None:
    edit(film, insert(0, 100))
    before = film.timeline()
    short = film.add_edit("short", (360, 640), copy=True)
    assert short.id == "test/short" and film.timeline() == before
    # A wide clip fills the tall frame, copied or new.
    edit(short, insert(100, 150))
    assert all(c.zoom and c.zoom.fill for c in short.timeline().video)
    picture = rendered(short, "short.mp4")[10]
    assert (picture.sum(-1) > 60).all()  # no black bars
    # Each has its own history.
    now = short.timeline().revision
    assert len(short.undo(now).video) == 1 and len(film.timeline().video) == 1
    assert [e.id for e in Project.open("test").edits()] == ["test/short"]
    assert Project.open("test/short").timeline().format.height == 640
    assert [p.id for p in Project.all()] == ["test"]


def test_one_edit_does_not_overwrite_or_judge_the_file_of_another(film: Project) -> None:
    edit(film, insert(0, 60))
    short = film.add_edit("short", None, copy=True)
    rendered(short, "mine.mp4")
    assert renders.made_file(short, "mine.mp4")["revision"] == 1
    with pytest.raises(UserError, match="test/short"):
        renders.made_file(film, "mine.mp4")
    with pytest.raises(UserError, match="another name"):
        renders.start_render(film, "mine.mp4")


@pytest.mark.parametrize("name", ["../x", "a/b", ".hidden", "", "a\0b"])
def test_an_edit_can_not_leave_its_folder(film: Project, name: str) -> None:
    with pytest.raises(UserError):
        film.add_edit(name, None, copy=False)
    with pytest.raises(UserError):
        Project.open(f"test/{name}")


def test_captions_need_a_transcript(film: Project) -> None:
    edit(film, insert(0, 60), SAY)
    next((film.work / "analysis").glob("*transcript*")).unlink()
    with pytest.raises(UserError, match="transcribe"):
        renders.start_render(film)
