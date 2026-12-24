"""`review` must catch faults planted in a finished file, and stay quiet about a good one."""

import json
import os
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path

import numpy as np
import pytest

from clipwrench.core import analysis, captions, exports, titles
from clipwrench.core.project import Project
from clipwrench.worker import sound
from clipwrench.worker.review import review
from clipwrench.worker.speech import Aligner
from tests.conftest import RATE, ffmpeg
from tests.integration.test_effects import H, W, insert, project_with, write_sound
from tests.integration.test_render import edit, run

FPS = 30
# Six "words" of noise, each 0.4 s long, 0.35 s apart, then the same again.
TEXT = "we fixed the old gas tank. now it holds the fuel again.".split()


@pytest.fixture
def talk(home: Path) -> Project:
    times = [(1 + 0.75 * n, 1.4 + 0.75 * n) for n in range(len(TEXT))]
    noise = np.random.default_rng(5).normal(0, 1, 12 * RATE)
    said = noise * 0.0003
    for a, b in times:
        said[int(a * RATE) : int(b * RATE)] = 0.08 * noise[int(a * RATE) : int(b * RATE)]
    wav = write_sound(home / "talk.wav", said)
    ffmpeg(
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=s={W}x{H}:r={FPS}",
        "-i",
        str(wav),
        "-shortest",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        str(home / "talk.mp4"),
    )
    ffmpeg("-f", "lavfi", "-i", f"testsrc2=s={W}x{H}:r={FPS}", "-t", "4", "-vf",
           "drawbox=enable='between(n,40,60)':c=black:t=fill", "-c:v", "libx264", "-preset",
           "ultrafast", "-pix_fmt", "yuv420p", str(home / "hole.mp4"))  # fmt: skip
    t = np.arange(12 * RATE) / RATE
    write_sound(home / "song.wav", 0.2 * np.sin(2 * np.pi * 700 * t))
    project = project_with(home / "talk.mp4", home / "hole.mp4", home / "song.wav")
    media = project.timeline().media["m1"]
    folder = project.work / "analysis"
    folder.mkdir(parents=True, exist_ok=True)
    audio = sound.load_mono(project.folder / "talk.mp4", folder, folder / "log")
    sound.save_levels(audio, analysis.cache_file(project, media, "sound", "levels"))
    words = [[a, b, text] for (a, b), text in zip(times, TEXT, strict=True)]
    analysis.cache_file(project, media, "transcript", "en").write_text(
        json.dumps({"language": "en", "aligned": True, "words": words}))  # fmt: skip
    return project


def judged(project: Project) -> dict:
    run(project)
    return review(project, "out.mp4", project.work / "log", lambda _: None)


def problems(report: dict) -> dict[str, dict]:
    return {f["check"]: f for f in report["findings"] if f["severity"] == "problem"}


GOOD = [
    insert(15, 158),
    insert(162, 300),
    {"op": "add_music", "media": "m3", "out": 281, "gain_db": -20},
    {"op": "add_title", "start": 10, "frames": 60, "lines": ["The gas tank"], "fade": 8},
]


def test_a_good_video_has_no_problems(talk: Project) -> None:
    edit(talk, *GOOD)
    report = judged(talk)
    assert report["problems"] == 0, report["findings"]
    assert report["levels"]["integrated_lufs"] == pytest.approx(-15, abs=1)
    assert report["frames"] == 281


def test_a_finished_review_is_not_started_over(
    talk: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A long one is done long after the first call gave up waiting."""
    from clipwrench.core import jobs, renders

    edit(talk, *GOOD)
    name = Path(run(talk)["output"]).name
    monkeypatch.setattr(jobs, "spawn_worker", lambda _: 0)
    first = renders.start_review(talk, name)
    jobs.update(first, status="done", result="{}")
    assert renders.start_review(talk, name) == first
    # With another transcript there is more to check.
    (talk.work / "analysis" / "new-transcript1-en.json").write_text("{}")
    assert renders.start_review(talk, name) != first


def test_missing_models_come_back_though_the_transcript_exists(
    talk: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After a reinstall review had no model, and transcribe only returned the old transcript."""
    from clipwrench.core import jobs
    from clipwrench.mcp.tools_listen import transcribe

    monkeypatch.setattr(jobs, "spawn_worker", lambda _: 0)
    with pytest.raises(Exception, match="581 MB"):
        transcribe(talk.id, "m1")
    assert "job_id" in transcribe(talk.id, "m1", allow_download=True, wait=0)


def test_clipped_word_is_found(talk: Project) -> None:
    edit(talk, insert(15, 158), insert(162, 300))
    word = next(w for w in analysis.load_speech(talk, talk.timeline().media["m1"], "en")[0]
                if w.text == "tank.")  # fmt: skip
    middle = round((word.start + word.end) / 2 * FPS)
    edit(talk, {"op": "trim_clip", "id": talk.timeline().video[0].id, "out": middle})
    found = problems(judged(talk))["clipped word"]
    assert "stops inside the word 'tank.'" in found["what"]
    assert found["frame"] == middle - 15
    assert str(round(word.end * FPS)) in found["fix"]


def test_black_frames_are_found_but_fades_are_not(talk: Project) -> None:
    edit(talk, insert(15, 158), insert(0, 100, "m2"), insert(162, 300))
    found = problems(judged(talk))["black"]
    assert found["frame"] == pytest.approx(143 + 40, abs=1) and "hole.mp4" in found["what"]
    ids = [c.id for c in talk.timeline().video]
    edit(talk, {"op": "remove", "id": ids[1]},
         {"op": "adjust_clip", "id": ids[0], "fade_in": 20, "fade_out": 20})  # fmt: skip
    assert "black" not in problems(judged(talk))


def test_loud_music_is_found(talk: Project) -> None:
    edit(talk, *GOOD)
    music = talk.timeline().music[0].id
    edit(talk, {"op": "set_gain", "id": music, "gain_db": -4})
    found = problems(judged(talk))["music"]
    assert music in found["what"] and "too loud" in found["what"]


def test_truncated_title_is_found(talk: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    """The renderer is made to lose the end of the text, as a bad font or box would."""
    from PIL import Image

    real: Callable = titles.draw

    def cut(title: titles.Title, width: int, height: int) -> titles.Drawn:
        import io

        drawn = real(title, width, height)
        art = Image.open(io.BytesIO(drawn.png))
        art.paste((0, 0, 0, 0), (round(art.width * 0.8), 0, art.width, art.height))
        data = io.BytesIO()
        art.save(data, "PNG")
        return titles.Drawn(data.getvalue(), drawn.x, drawn.y, drawn.width, drawn.height)

    edit(talk, *GOOD)
    with monkeypatch.context() as broken:
        broken.setattr(titles, "draw", cut)
        run(talk)
    report = review(talk, "out.mp4", talk.work / "log", lambda _: None)
    assert "not fully visible" in problems(report)["title"]["what"]


def test_title_too_short_to_read_is_found(talk: Project) -> None:
    edit(talk, *GOOD[:2], {"op": "add_title", "start": 10, "frames": 12,
                           "lines": ["A title with seven words in it"]})  # fmt: skip
    assert "too short to read" in problems(judged(talk))["title"]["what"]


def test_silence_and_missing_transcripts_are_said(talk: Project) -> None:
    edit(talk, insert(15, 158), {"op": "set_loudness", "lufs": None})
    for file in (talk.work / "analysis").glob("*transcript*"):
        file.unlink()
    report = judged(talk)
    assert any("talk.mp4: no transcript" in line for line in report["not_checked"])


def test_captions_follow_the_edit(talk: Project) -> None:
    edit(talk, insert(162, 300), insert(15, 158),
         {"op": "add_marker", "frame": 0, "label": "Start"},
         {"op": "add_marker", "frame": 138, "label": "The  tank"})  # fmt: skip
    timeline = talk.timeline()
    words = {"m1": analysis.load_speech(talk, timeline.media["m1"], "en")[0]}
    found = captions.spoken(timeline, words)
    text = " ".join(w.text for w in found)
    assert text == "now it holds the fuel again. we fixed the old gas tank."
    assert found[6].start == pytest.approx(138 / FPS + 0.5, abs=0.04)
    cues = captions.cues(found)
    assert all(len(line) <= 42 for c in cues for line in c.lines)
    assert all(a.end <= b.start for a, b in pairwise(cues))
    assert captions.srt(cues).startswith("1\n00:00:00,") and "-->" in captions.srt(cues)
    assert captions.vtt(cues).startswith("WEBVTT\n\n00:00:00.")
    chapters, doubts = captions.chapters(timeline)
    assert chapters == "0:00 Start\n0:05 The tank" and len(doubts) == 2


def test_exports_carry_every_cut(talk: Project) -> None:
    import xml.etree.ElementTree as ET

    edit(talk, *GOOD)
    timeline = talk.timeline()
    root = ET.fromstring(exports.mlt(talk, timeline))  # noqa: S314
    entries = root.findall("./playlist[@id='video']/entry")
    assert [(e.get("in"), e.get("out")) for e in entries] == [("15", "157"), ("162", "299")]
    assert Path(root.findtext("./producer/property[@name='resource']") or "").exists()
    data = json.loads(exports.otio(talk, timeline))
    clips = data["tracks"]["children"][0]["children"]
    assert [c["source_range"]["duration"]["value"] for c in clips] == [143, 138]
    assert exports.left_out(timeline) == ["1 titles", "automatic loudness"]


@pytest.mark.skipif(not os.environ.get("CLIPWRENCH_TEST_MODELS"), reason="needs the speech models")
def test_real_speech_is_listened_to(home: Path) -> None:
    """With the real models: whole sentences pass, and a torn word is caught."""
    import subprocess

    from clipwrench.worker.analyze import analyze

    (home / "common").mkdir()
    (home / "common/models").symlink_to(Path(os.environ["CLIPWRENCH_TEST_MODELS"]).resolve())
    said = ("The fuel tank was leaking from the bottom seam. <break time='900ms'/> "
            "So we welded a new plate over it. <break time='900ms'/> "
            "Then we painted everything red.")  # fmt: skip
    wav = home / "said.wav"
    subprocess.run(["espeak-ng", "-m", "-s", "140", "-w", str(wav), f"<speak>{said}</speak>"],
                   check=True)  # fmt: skip
    ffmpeg(
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=s={W}x{H}:r={FPS}",
        "-i",
        str(wav),
        "-shortest",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-ar",
        str(RATE),
        str(home / "talk.mp4"),
    )
    project = project_with(home / "talk.mp4")
    analyze("transcript", project, {"media": "m1", "variant": "en"}, home / "log", lambda _: None)
    timeline = project.timeline()
    words, levels = analysis.load_speech(project, timeline.media["m1"], "en")
    total = timeline.media["m1"].frames(timeline.format)
    phrases = analysis.phrases(words, levels, timeline.format, total)
    edit(project, *(insert(p.start, p.out) for p in (phrases[0], phrases[-1])))
    report = judged(project)
    assert report["problems"] == 0, report["findings"]
    assert report["cuts_listened_to"] == 3 and report["not_checked"] == []

    word = next(w for w in words if "leak" in w.text)
    torn = round((word.start + word.end) / 2 * FPS)
    edit(project, {"op": "trim_clip", "id": project.timeline().video[0].id, "out": torn})
    assert "leak" in problems(judged(project))["clipped word"]["what"]
    audio = sound.load_mono(project.folder / "talk.mp4", home, home / "log")
    assert len(Aligner().letters_in(audio[: 2 * 16000])) > 5
