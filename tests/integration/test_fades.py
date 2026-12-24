"""How fades and dissolves sound, judged by the samples of the finished file."""

import json
from pathlib import Path

import numpy as np
import pytest

from clipwrench.core import analysis, crossfade
from clipwrench.core.errors import UserError
from clipwrench.core.project import Project
from tests.conftest import RATE, ffmpeg, read_sound
from tests.integration.test_effects import SMALL, gray_frames, insert
from tests.integration.test_render import edit, run

FPS = 30


def tone(path: Path, hertz: int) -> Path:
    ffmpeg("-f", "lavfi", "-i", "color=0x808080:s=640x360:r=30", "-f", "lavfi", "-i",
           f"sine=f={hertz}:r={RATE}", "-t", "6", "-c:v", "libx264", "-preset", "ultrafast",
           "-c:a", "aac", "-b:a", "192k", str(path))  # fmt: skip
    return path


def transcript(project: Project, media_id: str, *words: tuple[float, float, str]) -> None:
    media = project.timeline().media[media_id]
    (project.work / "analysis").mkdir(parents=True, exist_ok=True)
    analysis.cache_file(project, media, "transcript", "en").write_text(
        json.dumps({"language": "en", "aligned": True, "words": words})
    )
    np.save(analysis.cache_file(project, media, "sound", "levels"), np.full(1200, -3000, np.int16))


def level(sound: np.ndarray, hertz: int, frame: float) -> float:
    """How strong one tone is around a frame."""
    middle, half = round(frame * RATE / FPS), RATE // 50
    part = sound[middle - half : middle + half, 0]
    wave = np.exp(-2j * np.pi * hertz * np.arange(len(part)) / RATE)
    return float(2 * abs((part * wave * np.hanning(len(part)) * 2).mean()))


@pytest.fixture
def two(home: Path) -> Project:
    """440 Hz for 60 frames, then 880 Hz, which dissolves in over 30."""
    project = Project.create("test", SMALL)
    for name, hertz in (("a.mp4", 440), ("b.mp4", 880)):
        tone(project.folder / name, hertz)
        project.add_media(project.timeline().revision, name)
    edit(project, insert(0, 60), insert(30, 120, "m2"))
    edit(project, {"op": "adjust_clip", "id": project.timeline().video[1].id, "dissolve": 30})
    return project


def heard(project: Project, **more: object) -> np.ndarray:
    return read_sound(Path(run(project, **more)["output"]))


def test_a_dissolve_blends_the_sound(two: Project) -> None:
    transcript(two, "m1")
    transcript(two, "m2")
    sound = heard(two)
    assert len(sound) == pytest.approx(150 * RATE / FPS, abs=1100)
    full = level(sound, 440, 40)
    old = [level(sound, 440, f) / full for f in range(62, 90, 3)]
    new = [level(sound, 880, f) / level(sound, 880, 120) for f in range(62, 90, 3)]
    assert (np.diff(old) < 0).all() and (np.diff(new) > 0).all()
    assert old[0] > 0.95 and old[-1] < 0.2 and level(sound, 440, 95) / full < 0.02
    power = np.square(old) + np.square(new)
    assert power == pytest.approx(np.ones(len(power)), abs=0.12)  # no dip in the middle
    # No click where the old clip goes on past its end.
    around = sound[round(59 * RATE / FPS) : round(61 * RATE / FPS), 0]
    assert np.abs(np.diff(around, 2)).max() < 0.02


def test_a_dissolve_never_lets_in_a_word_that_was_cut(two: Project) -> None:
    transcript(two, "m1", (1.0, 1.5, "kept."), (2.4, 2.8, "cut"))  # 12 frames after the end
    transcript(two, "m2")
    sound = heard(two)
    full = level(sound, 440, 40)
    assert level(sound, 440, 64) / full > 0.5
    assert max(level(sound, 440, f) for f in range(73, 90)) / full < 0.02


def test_the_first_word_of_the_next_clip_is_not_faded(two: Project) -> None:
    transcript(two, "m1")
    transcript(two, "m2", (1.5, 1.9, "Hello"))  # 15 frames into the clip
    sound = heard(two)
    assert level(sound, 880, 76) == pytest.approx(level(sound, 880, 120), rel=0.03)


def test_without_a_transcript_the_sound_cuts_over(two: Project) -> None:
    transcript(two, "m2")
    result = run(two)
    sound = read_sound(Path(result["output"]))
    assert level(sound, 440, 62) / level(sound, 440, 40) < 0.02
    assert any("not transcribed" in w for w in result["warnings"])


def test_a_part_that_begins_inside_a_dissolve_sounds_the_same(two: Project) -> None:
    transcript(two, "m1")
    transcript(two, "m2")
    part = heard(two, span=(70, 150))
    whole = heard(two)
    for frame in (72, 76, 80, 85):
        ratio = level(part, 440, frame - 70) / level(part, 440, 72 - 70)
        assert ratio == pytest.approx(level(whole, 440, frame) / level(whole, 440, 72), abs=0.06)


def test_a_slowed_clip_and_one_that_carries_on(two: Project) -> None:
    for media in ("m1", "m2"):
        transcript(two, media)
    first, second = two.timeline().video
    edit(two, {"op": "adjust_clip", "id": first.id, "speed": 0.5})
    assert crossfade.blends(two, two.timeline())[0] == {1: crossfade.Blend(30, 30)}
    sound = heard(two)
    assert 0.5 < level(sound, 440, 130) / level(sound, 440, 100) < 0.95
    edit(two, {"op": "remove", "id": second.id}, insert(60, 120))
    edit(two, {"op": "adjust_clip", "id": first.id, "speed": 1},
         {"op": "adjust_clip", "id": two.timeline().video[1].id, "dissolve": 30})  # fmt: skip
    assert crossfade.blends(two, two.timeline())[0] == {}


def test_a_sound_near_speech_ends_the_blend() -> None:
    """An 'um' the recognizer left out is not in the transcript, but it can be heard."""
    db = np.full(2000, -60.0)
    db[200:400] = db[1000:1600] = -20  # speech at 1 to 2 s, a long sound from 5 to 8 s
    db[440:480] = -20  # something at 2.2 s
    heard = crossfade._Heard([analysis.Word(1.0, 2.0, "so.")], analysis.Levels(db), 0.05)
    assert crossfade._room_after(heard, 2.05) == pytest.approx(0.15, abs=0.01)
    assert crossfade._room_after(heard, 5.5) == float("inf")  # an engine, far from any speech


@pytest.mark.parametrize("dark", [True, False])
def test_picture_and_sound_can_fade_apart(two: Project, dark: bool) -> None:
    """The picture goes dark while the sound stays, or the other way around."""
    last = two.timeline().video[1].id
    fades = {"fade_out": 30, "sound_fade_out": 0} if dark else {"sound_fade_out": 30}
    edit(two, {"op": "adjust_clip", "id": last, **fades})
    result = run(two)
    sound = read_sound(Path(result["output"]))
    ends = level(sound, 880, 146) / level(sound, 880, 110)
    before, after = gray_frames(Path(result["output"]), [110, 148]).mean((1, 2))
    if dark:
        assert ends > 0.95 and after < 30
    else:
        assert ends < 0.3 and after == pytest.approx(before, abs=2)


def test_splitting_keeps_each_fade_at_its_own_end(two: Project) -> None:
    last = two.timeline().video[1].id
    edit(two, {"op": "adjust_clip", "id": last, "sound_fade_in": 10, "sound_fade_out": 20})
    edit(two, {"op": "split_clip", "id": last, "offset": 45})
    a, b = two.timeline().video[1:]
    assert (a.sound_in, a.sound_out, b.sound_in, b.sound_out) == (10, 0, 0, 20)
    with pytest.raises(UserError, match="fades are longer"):
        edit(two, {"op": "adjust_clip", "id": b.id, "sound_fade_out": 60})
