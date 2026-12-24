"""A folder of files to a finished render, using only MCP tools."""

import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import anyio
import numpy as np
import pytest

from clipwrench.core.speech_models import ALIGNER_EN, WHISPER_EN
from tests.client import SERVER, call, connect, finish, look, refused
from tests.conftest import RATE, W, ffmpeg, read_numbers

MODELS = os.environ.get("CLIPWRENCH_TEST_MODELS")
PAUSE = '<break time="900ms"/>'
SAID = PAUSE.join(
    ["First we remove the old tank.", "Then we clean the metal.", "Finally we paint it red."]
)


def fill(home: Path, footage: dict[str, Path], name: str = "My trip") -> Path:
    folder = home / "media" / name
    folder.mkdir(parents=True)
    for path in footage.values():
        shutil.copy(path, folder)
    return folder


def numbers_in(jpeg: bytes, home: Path) -> int:
    path = home / "look.jpg"
    path.write_bytes(jpeg)
    ask = "ffprobe -v error -show_entries stream=width,height -of csv=p=0".split()
    size = subprocess.run([*ask, str(path)], capture_output=True, text=True, check=True)
    width, height = map(int, size.stdout.strip().split(","))
    return read_numbers(path, width, height)[0]


def test_folder_to_finished_render(home: Path, footage: dict[str, Path]) -> None:
    folder = fill(home, footage)
    before = {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in folder.glob("*.mov")}

    async def edit() -> dict:
        async with connect() as c:
            assert (await call(c, "project_list"))["folders_without_a_project"] == ["My trip"]
            project = (await call(c, "project_create", name="My trip"))["project"]
            scan = await call(c, "media_scan", project=project)
            assert scan["total"] == 2 and scan["format"] == {
                "width": 640,
                "height": 360,
                "fps": "60",
                "hdr": None,
            }
            ids = {f["file"]: f["media"] for f in scan["files"]}
            exact = ids["exact.mov"]
            again = await call(c, "media_scan", project=project)
            assert again["revision"] == scan["revision"]  # looking twice changes nothing

            texts, (sheet,) = await look(c, "view_contact_sheet", project=project, source=exact)
            assert "0 to 900" in texts[0] and len(sheet) < 600_000
            _, stills = await look(
                c, "view_frames", project=project, source=exact, frames=[0, 457, 899]
            )
            assert [numbers_in(s, home) for s in stills] == [0, 457, 899]
            scenes = await finish(c, "find_scenes", project=project, media=exact)
            assert scenes["status"] == "done"
            sound = await finish(c, "analyze_audio", project=project, media=exact)
            assert sound["integrated_lufs"] is not None

            edits = [
                {"op": "insert_clip", "media": exact, "in": a, "out": a + 50}
                for a in (100, 300, 700)
            ]
            done = await call(c, "timeline_edit", project=project,
                              expected_revision=scan["revision"], edits=edits)  # fmt: skip
            assert done["length_frames"] == 150 and len(done["new_ids"]) == 3
            stale = await refused(c, "timeline_edit", project=project,
                                  expected_revision=scan["revision"], edits=edits)  # fmt: skip
            assert "revision" in stale
            assert (await call(c, "timeline_validate", project=project))["ready"]
            _, stills = await look(
                c, "view_frames", project=project, source="timeline", frames=[49, 50, 149]
            )
            assert [numbers_in(s, home) for s in stills] == [149, 300, 749]

            part = await finish(c, "preview_render", project=project, start=40, end=60)
            assert part["status"] == "done", part
            assert part["result"]["frames"] == 20
            job = await call(c, "render_start", project=project, file_name="trip.mp4")
            job = await finish(c, "job_status", job_id=job["job_id"])
            assert job["status"] == "done", job
            _, stills = await look(
                c, "view_frames", project=project, source="output/trip.mp4", frames=[0, 149]
            )
            assert [numbers_in(s, home) for s in stills] == [100, 749]
            assert (await call(c, "project_open", project=project))["output_files"] == [
                "output/trip.mp4"
            ]
            return job["result"]

    result = anyio.run(edit)
    wanted = [*range(100, 150), *range(300, 350), *range(700, 750)]
    assert read_numbers(Path(result["output"])) == wanted
    after = {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in folder.glob("*.mov")}
    assert after == before  # originals untouched


def test_a_render_outlives_its_client(home: Path, footage: dict[str, Path]) -> None:
    fill(home, footage, "long")

    async def begin() -> str:
        async with connect() as c:
            await call(c, "project_create", name="long")
            revision = (await call(c, "media_scan", project="long"))["revision"]
            edits = [
                {"op": "insert_clip", "media": "m1", "in": i, "out": i + 400} for i in range(20)
            ]
            await call(c, "timeline_edit", project="long", expected_revision=revision, edits=edits)
            return (await call(c, "render_start", project="long"))["job_id"]

    async def follow(job_id: str) -> dict:
        async with connect() as c:
            return await finish(c, "job_status", job_id=job_id)

    job = anyio.run(follow, anyio.run(begin))
    assert job["status"] == "done" and job["result"]["frames"] == 8000


def test_cancel_stops_the_job_and_leaves_no_file(home: Path, footage: dict[str, Path]) -> None:
    folder = fill(home, footage, "stop")

    async def go() -> dict:
        async with connect() as c:
            await call(c, "project_create", name="stop")
            revision = (await call(c, "media_scan", project="stop"))["revision"]
            edits = [
                {"op": "insert_clip", "media": "m1", "in": i, "out": i + 800} for i in range(40)
            ]
            await call(c, "timeline_edit", project="stop", expected_revision=revision, edits=edits)
            job = await call(c, "render_start", project="stop")
            assert job["status"] in ("queued", "running")
            return await call(c, "job_cancel", job_id=job["job_id"])

    assert anyio.run(go)["status"] == "cancelled"
    assert not list((folder / "output").glob("*")) + list((folder / "output").glob(".*"))


def test_errors_say_what_to_do(home: Path, footage: dict[str, Path]) -> None:
    folder = fill(home, footage, "p")
    (home / "secret.mov").write_bytes(b"x")
    (folder / "link.mov").symlink_to(home / "secret.mov")

    async def go() -> None:
        async with connect() as c:
            await call(c, "project_create", name="p")
            scan = await call(c, "media_scan", project="p")
            assert "link.mov" not in [f["file"] for f in scan["files"]]
            for source in ("../secret.mov", "/etc/passwd", "output/../../secret.mov", "link.mov"):
                assert await refused(c, "view_frames", project="p", source=source, frames=[0])
            assert await refused(c, "project_open", project="../p")
            assert "0 to 899" in await refused(
                c, "view_frames", project="p", source="m1", frames=[900]
            )
            text = await refused(c, "transcribe", project="p", media="m1")
            assert "581 MB" in text and "allow_download" in text
            assert "transcribe" in await refused(c, "transcript_read", project="p", media="m1")
            assert await refused(c, "render_start", project="p", file_name="../../evil.mp4")
            assert "Insert" in await refused(c, "render_start", project="p")
            assert "job_list" in await refused(c, "job_status", job_id="nope")

    anyio.run(go)


def test_odd_file_names_and_labels(home: Path, footage: dict[str, Path]) -> None:
    folder = home / "media" / "odd"
    folder.mkdir(parents=True)
    name = "it's 100%: [a],b;c=\\d été 日本.mov"
    shutil.copy(footage["exact"], folder / name)

    async def go() -> None:
        async with connect() as c:
            await call(c, "project_create", name="odd")
            scan = await call(c, "media_scan", project="odd")
            assert scan["files"][0]["file"] == name
            _, images = await look(c, "view_contact_sheet", project="odd", source="m1", count=30)
            assert images
            edit = [{"op": "insert_clip", "media": "m1", "in": 5, "out": 25}]
            await call(
                c, "timeline_edit", project="odd", expected_revision=scan["revision"], edits=edit
            )
            job = await call(c, "render_start", project="odd")
            job = await finish(c, "job_status", job_id=job["job_id"])
            assert job["status"] == "done", job

    anyio.run(go)


def test_contact_sheet_labels_are_drawn(home: Path, footage: dict[str, Path]) -> None:
    """The label must add light text on a dark box in every cell, not an empty box."""
    from fractions import Fraction

    from clipwrench.core.pictures import CELL_WIDTH, Shot, contact_sheet

    shots = [Shot(footage["exact"], n, "0:01:02  f3") for n in (0, 0, 0)]
    path = home / "sheet.jpg"
    path.write_bytes(contact_sheet(shots, Fraction(60), (640, 360)))
    raw = ffmpeg("-i", str(path), "-f", "rawvideo", "-pix_fmt", "gray", "-")
    image = np.frombuffer(raw, np.uint8).reshape(-1, CELL_WIDTH * 3 + 8)
    for cell in range(3):
        left = cell * (CELL_WIDTH + 4)
        label = image[-28:, left : left + 110]
        assert 0.03 < (label > 170).mean() < 0.5


def test_stdout_carries_only_protocol(home: Path, footage: dict[str, Path]) -> None:
    fill(home, footage, "p")
    ask = [("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                           "clientInfo": {"name": "raw", "version": "1"}}),
           ("tools/call", {"name": "project_create", "arguments": {"name": "p"}}),
           ("tools/call", {"name": "media_scan", "arguments": {"project": "p"}}),
           ("tools/call", {"name": "analyze_audio", "arguments": {"project": "p", "media": "m1"}}),
           ("tools/call", {"name": "view_frames",
                           "arguments": {"project": "p", "source": "m1", "frames": [5]}}),
           ("tools/call", {"name": "no_such_tool", "arguments": {}})]  # fmt: skip
    with subprocess.Popen(SERVER, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True) as proc:  # fmt: skip
        assert proc.stdin and proc.stdout
        for number, (method, params) in enumerate(ask):
            message = {"jsonrpc": "2.0", "id": number, "method": method, "params": params}
            proc.stdin.write(json.dumps(message) + "\n")
            if number == 0:
                proc.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
            proc.stdin.flush()
            while json.loads(line := proc.stdout.readline()).get("id") != number:
                pass
            assert json.loads(line)["jsonrpc"] == "2.0"
        proc.stdin.close()
        assert proc.stdout.read() == ""


@pytest.fixture
def http(home: Path) -> Iterator[tuple[str, str]]:
    port = 20000 + os.getpid() % 20000
    command = [sys.executable, "-m", "clipwrench.cli.main", "serve", "--port", str(port)]
    with subprocess.Popen(command, stderr=subprocess.PIPE, text=True) as proc:
        assert proc.stderr
        url = proc.stderr.readline().split(maxsplit=1)[1].strip()
        token = proc.stderr.readline().split()[1]
        for _ in range(100):
            try:
                urllib.request.urlopen(url)  # noqa: S310
            except urllib.error.HTTPError:
                break  # it answered
            except urllib.error.URLError:
                time.sleep(0.05)
        yield url, token
        proc.send_signal(signal.SIGINT)


def test_http_needs_the_token_and_a_local_origin(http: tuple[str, str], home: Path) -> None:
    url, token = http
    body = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                       "clientInfo": {"name": "raw", "version": "1"}}}  # fmt: skip
    accept = {"Accept": "application/json, text/event-stream"}

    def status(**headers: str) -> int:
        headers = {**accept, "Content-Type": "application/json", **headers}
        request = urllib.request.Request(url, json.dumps(body).encode(), headers)  # noqa: S310
        try:
            with urllib.request.urlopen(request) as answer:  # noqa: S310
                return int(answer.status)
        except urllib.error.HTTPError as exc:
            return exc.code

    good = f"Bearer {token}"
    assert status() == status(Authorization="Bearer wrong") == status(Authorization=token) == 401
    assert status(Authorization=good) == 200
    assert status(Authorization=good, Origin="https://evil.example") == 403
    assert status(Authorization=good, Host="evil.example") in (403, 421)
    assert (home / "common/state/http-token").stat().st_mode & 0o077 == 0


def test_listening_beyond_this_machine_must_be_asked_for() -> None:
    command = [sys.executable, "-m", "clipwrench.cli.main", "serve", "--host", "192.0.2.1"]
    done = subprocess.run(command, capture_output=True, text=True, timeout=20)
    assert done.returncode == 2 and "--lan" in done.stderr


@pytest.mark.skipif(not MODELS, reason="set CLIPWRENCH_TEST_MODELS to a folder with the models")
def test_speech_to_clean_cuts(home: Path) -> None:
    (home / "common").mkdir()
    (home / "common/models").symlink_to(Path(str(MODELS)).resolve())
    assert WHISPER_EN.installed and ALIGNER_EN.installed
    folder = home / "media" / "talk"
    folder.mkdir(parents=True)
    wav = home / "said.wav"
    subprocess.run(
        ["espeak-ng", "-m", "-s", "140", "-w", str(wav), f"<speak>{SAID}</speak>"], check=True
    )
    picture = ("-f", "lavfi", "-i", f"testsrc2=s={W}x360:r=60")
    codec = ("-c:v", "libx264", "-preset", "ultrafast", "-ar", str(RATE))
    ffmpeg(*picture, "-i", str(wav), "-shortest", *codec, str(folder / "talk.mp4"))

    async def go() -> None:
        async with connect() as c:
            await call(c, "project_create", name="talk")
            await call(c, "media_scan", project="talk")
            done = await finish(c, "transcribe", project="talk", media="m1")
            assert done["status"] == "done", done
            read = await call(c, "transcript_read", project="talk", media="m1")
            assert read["pacing"] == "relaxed" and read["total"] == 3
            assert not any("mid_sentence" in p for p in read["phrases"])

            async def edit(edits: list[dict]) -> dict:
                now = (await call(c, "project_open", project="talk"))["revision"]
                return await call(
                    c, "timeline_edit", project="talk", expected_revision=now, edits=edits
                )

            whole = read["phrases"][0]
            first = {"op": "insert_clip", "media": "m1", "in": whole["in"], "out": whole["out"]}
            done = await edit([first])
            assert "warnings" not in done, done
            done = await edit(
                [{"op": "trim_clip", "id": done["new_ids"][0], "out": whole["in"] + 60}]
            )
            assert "stops in the middle of a sentence" in done["warnings"][0]
            got = await call(c, "timeline_get", project="talk")
            assert got["video"][0]["cuts_off_sentence_at"] == ["end"]
            pace = {"op": "set_pacing", "pacing": "tight"}
            done = await edit([{"op": "remove", "id": got["video"][0]["id"]}, pace])

            read = await call(c, "transcript_read", project="talk", media="m1")
            text = [p["text"].lower() for p in read["phrases"]]
            assert len(text) == 3, text
            assert "tank" in text[0] and "metal" in text[1] and "red" in text[2]
            assert not any("tight" in p for p in read["phrases"])
            quiet = await call(c, "find_silence", project="talk", media="m1", minimum_ms=700)
            assert len(quiet["silences"]) >= 2
            for (a, b), before, after in zip(
                quiet["silences"][-2:], read["phrases"], read["phrases"][1:], strict=False
            ):
                assert before["in"] < a < b < after["out"]
            one = await call(
                c, "transcript_read", project="talk", media="m1", search="metal", words=True
            )
            assert one["total"] == 1 and one["phrases"][0]["words"]
            edits = [{"op": "insert_clip", "media": "m1", "in": p["in"], "out": p["out"]}
                     for p in (read["phrases"][2], read["phrases"][0])]  # fmt: skip
            await edit(edits)
            says = [
                v["says"].lower() for v in (await call(c, "timeline_get", project="talk"))["video"]
            ]
            assert says == [text[2], text[0]]

    anyio.run(go)


def test_a_misspelled_argument_is_refused_by_name(home: Path) -> None:
    async def go() -> str:
        async with connect(*SERVER) as client:
            return await refused(client, "project_create", name="a", widht=1920)

    said = anyio.run(go)
    assert "widht" in said and "width" in said
