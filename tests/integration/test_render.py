"""Rendering: exact frames, sound in step, resuming, fallbacks and clear errors."""

import json
import os
import shutil
import signal
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
from pydantic import TypeAdapter

from clipwrench.core import encoders, jobs
from clipwrench.core.edits import Edit
from clipwrench.core.encoders import Encoder
from clipwrench.core.errors import UserError
from clipwrench.core.project import Project
from clipwrench.core.renders import start_render
from clipwrench.core.timeline import Format
from clipwrench.worker.render import render
from tests.conftest import RATE, click_times, read_numbers, read_sound

EDITS = TypeAdapter(list[Edit])


def make_project(footage: dict[str, Path], fmt: Format | None = None) -> Project:
    project = Project.create("test", fmt)
    for number, path in enumerate(footage.values(), 1):
        shutil.copy(path, project.folder)
        project.add_media(number, path.name)
    return project


def edit(project: Project, *edits: dict) -> None:
    project.edit(project.timeline().revision, EDITS.validate_python(list(edits)))


def twenty_clips() -> list[dict]:
    """Uneven lengths from both files, including both ends of each."""
    clips = [("m1", 0, 60), ("m2", 0, 45), ("m1", 899, 900), ("m2", 837, 897)]
    clips += [("m1" if i % 3 else "m2", 37 * i + 11, 37 * i + 11 + 30 + (i * 17) % 61)
              for i in range(16)]  # fmt: skip
    return [{"op": "insert_clip", "media": m, "in": a, "out": b} for m, a, b in clips]


def wait(job_id: str, until: Callable[[dict], bool], seconds: float = 90) -> dict:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        job = jobs.get(job_id)
        assert job is not None
        if until(job):
            return job
        time.sleep(0.05)
    raise AssertionError(f"timed out: {job}")


def finished(job: dict) -> bool:
    return job["status"] not in jobs.ACTIVE


def check_frames_and_sync(project: Project, output: Path) -> None:
    timeline = project.timeline()
    shown = read_numbers(output)
    assert len(shown) == timeline.frames
    at = 0
    for clip in timeline.video:
        got = shown[at : at + clip.frames]
        if clip.media == "m1":
            assert got == list(range(clip.start_in, clip.out)), clip
        else:  # 60.2 fps conformed to 60: the nearest source frame, never drifting
            ideal = [f * 60.2 / 60 for f in range(clip.start_in, clip.out)]
            assert max(abs(a - b) for a, b in zip(got, ideal, strict=True)) <= 0.75, clip
        at += clip.frames
    sound = read_sound(output)
    assert abs(len(sound) / RATE - timeline.frames / 60) <= 1 / 60
    clicks = click_times(sound)
    assert len(clicks) > 20
    for when in clicks:  # a click must coincide with a frame whose number divides by 30
        near = shown[max(int(when * 60) - 1, 0) : int(when * 60) + 3]
        assert any(n % 30 == 0 for n in near), (when, near)


def test_twenty_clips_survive_a_crash_and_resume(footage: dict[str, Path]) -> None:
    project = make_project(footage)
    edit(project, *twenty_clips())
    cache = project.work / "cache"
    job_id = start_render(project)
    assert start_render(project) == job_id  # asking twice does not render twice
    wait(job_id, lambda _: len(list(cache.glob("[!p]*.mp4"))) >= 6)
    job = wait(job_id, lambda j: j["pid"] is not None)
    children = Path(f"/proc/{job['pid']}/task/{job['pid']}/children").read_text().split()
    os.kill(job["pid"], signal.SIGKILL)
    kept = {p: p.stat().st_mtime_ns for p in cache.glob("[!p]*.mp4")}
    assert wait(job_id, finished)["status"] == "interrupted"
    time.sleep(0.3)
    assert not any(jobs.process_start_time(int(pid)) for pid in children)  # no orphans

    assert jobs.resume_interrupted() == [job_id]
    job = wait(job_id, finished)
    assert job["status"] == "done", job["error"]
    result = json.loads(job["result"])
    assert result["pieces_reused"] == len(kept) >= 6
    assert result["pieces_rendered"] == 20 - len(kept)
    assert all(p.stat().st_mtime_ns == when for p, when in kept.items())
    assert result["warnings"] == []
    check_frames_and_sync(project, Path(result["output"]))


def run(project: Project, **more: object) -> dict:
    log = project.work / "test.log"
    return render(project, project.timeline().revision, "out.mp4", log, lambda _: None, **more)


def test_one_change_rerenders_one_piece(footage: dict[str, Path]) -> None:
    project = make_project(footage)
    edit(project, *twenty_clips()[:6])
    assert run(project)["pieces_rendered"] == 6
    ids = [c.id for c in project.timeline().video]
    edit(
        project,
        {"op": "trim_clip", "id": ids[4], "out": 40},
        {"op": "move_clip", "id": ids[0], "index": 3},
    )
    result = run(project)
    assert (result["pieces_rendered"], result["pieces_reused"]) == (1, 5)
    assert len(read_numbers(Path(result["output"]))) == project.timeline().frames


def test_ntsc_rate_and_other_size(footage: dict[str, Path]) -> None:
    project = make_project(footage, Format(width=426, height=240, fps=(30000, 1001)))
    edit(
        project,
        *(
            {"op": "insert_clip", "media": "m1", "in": 7 * i, "out": 7 * i + 50 + i}
            for i in range(7)
        ),
    )
    result = run(project)
    assert result["frames"] == project.timeline().frames == 371
    assert abs(result["audio_seconds"] - 371 * 1001 / 30000) < 0.034


def test_music_gain_fades_and_position(footage: dict[str, Path], home: Path) -> None:
    project = make_project(footage)
    tone = np.sin(2 * np.pi * 440 * np.arange(RATE * 4) / RATE).astype(np.float32) * 0.5
    raw = home / "tone.f32"
    raw.write_bytes(np.stack([tone, tone], 1).tobytes())
    from tests.conftest import ffmpeg

    ffmpeg(
        "-f",
        "f32le",
        "-ar",
        str(RATE),
        "-ac",
        "2",
        "-i",
        str(raw),
        str(project.folder / "tone.wav"),
    )
    revision = project.timeline().revision
    _, tone_id = project.add_media(revision, "tone.wav")
    edit(project, {"op": "set_loudness", "lufs": None},
         {"op": "insert_clip", "media": "m1", "in": 1, "out": 29},
         {"op": "insert_clip", "media": "m1", "in": 31, "out": 59},
         {"op": "insert_clip", "media": "m1", "in": 61, "out": 89},
         {"op": "insert_clip", "media": "m1", "in": 91, "out": 119},
         {"op": "add_music", "media": tone_id, "start": 20, "out": 80, "gain_db": -20,
          "fade_in": 20, "fade_out": 20})  # fmt: skip
    sound = read_sound(Path(run(project)["output"]))[:, 0]
    level = lambda a, b: 20 * np.log10(np.sqrt(np.mean(sound[a * 800 : b * 800] ** 2)) + 1e-9)  # noqa: E731
    assert level(0, 18) < -70 and level(103, 111) < -70
    assert level(45, 75) == pytest.approx(-29.0, abs=0.5)  # 0.5 sine is -9 dB, less 20
    assert level(22, 26) < level(30, 34) < level(45, 49)


def test_encoder_that_fails_midway_falls_back(
    footage: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    project = make_project(footage)
    edit(project, *twenty_clips()[:3])
    real = encoders.choose_encoder
    broken = Encoder("broken_gpu", "h264")

    def choose(skip: frozenset[str] = frozenset(), hdr: bool = False) -> tuple:
        return real(skip, hdr) if "broken_gpu" in skip else (broken, [])

    monkeypatch.setattr(encoders, "choose_encoder", choose)
    result = run(project)
    assert "Clip 1 (c3, exact.mov)" in result["encoders_failed"]["broken_gpu"]
    assert result["frames"] == project.timeline().frames


def test_missing_filter_is_found_before_work_starts(
    footage: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert encoders.missing_filters(("fps", "no_such_filter")) == ["no_such_filter"]
    project = make_project(footage)
    edit(project, *twenty_clips()[:1])
    monkeypatch.setattr(encoders, "missing_filters", lambda _: ["alimiter"])
    with pytest.raises(UserError, match="lacks: alimiter"):
        run(project)
    assert not (project.work / "cache").exists()


def test_damaged_source_is_reported(footage: dict[str, Path]) -> None:
    project = make_project(footage)
    victim = project.folder / "exact.mov"
    data = bytearray(victim.read_bytes())
    middle = len(data) // 3
    data[middle:-200_000] = bytes(len(data) - 200_000 - middle)
    victim.write_bytes(data)
    revision = project.timeline().revision
    _, media_id = project.add_media(revision, "exact.mov")
    edit(project, {"op": "insert_clip", "media": "m1", "in": 0, "out": 30})
    with pytest.raises(UserError, match=r"exact\.mov has changed since it was added"):
        run(project)
    edit(project, {"op": "remove", "id": project.timeline().video[0].id},
         {"op": "insert_clip", "media": media_id, "in": 600, "out": 700})  # fmt: skip
    for _ in range(2):  # the second render reuses the piece and must still warn
        [text] = run(project)["warnings"]
        assert text.startswith("Clip 1 (") and "exact.mov" in text and "may freeze" in text
    edit(project, {"op": "trim_clip", "id": project.timeline().video[0].id, "in": 0, "out": 60})
    assert run(project)["warnings"] == []


def test_failed_piece_error_is_readable(
    footage: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    project = make_project(footage)
    edit(project, *twenty_clips()[:2])
    monkeypatch.setattr(encoders, "CANDIDATES", (Encoder("broken_gpu", "h264"),))
    monkeypatch.setattr(encoders, "test_encoder", lambda e: encoders.EncoderTest(e.name, True, ""))
    with pytest.raises(UserError) as error:
        run(project)
    text = str(error.value)
    assert "Clip 1 (c3, exact.mov) at 0:00:00+0f" in text and "Full log:" in text
    assert "part-" not in text


def test_cancel_and_queue(footage: dict[str, Path]) -> None:
    project = make_project(footage)
    edit(project, *twenty_clips())
    first = start_render(project, "one.mp4")
    wait(first, lambda j: j["status"] == "running" and j["progress"] > 0)
    second = start_render(project, "two.mp4")
    wait(second, lambda j: j["pid"] is not None)
    assert jobs.get(second)["status"] == "queued"  # one heavy job at a time
    jobs.cancel(second)
    assert wait(second, finished, 5)["status"] == "cancelled"
    assert not finished(jobs.get(first))
    jobs.cancel(first)
    assert wait(first, finished, 10)["status"] == "cancelled"
    assert list(project.output.iterdir()) == []


def test_worker_is_its_own_session(footage: dict[str, Path]) -> None:
    project = make_project(footage)
    edit(project, *twenty_clips()[:2])
    job = wait(start_render(project), lambda j: j["pid"] is not None)
    if (session := subprocess.run(["ps", "-o", "sid=", "-p", str(job["pid"])], capture_output=True,
                                  text=True).stdout.strip()):  # fmt: skip
        assert int(session) == job["pid"] != os.getsid(0)
    assert wait(job["id"], finished)["status"] == "done"
