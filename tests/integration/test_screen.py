"""The terminal screen and the commands, driven the way a person does it."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import anyio
import pytest
from textual.widgets import DataTable, RichLog, Static, TabbedContent

from clipwrench.core import activity, connect, health, jobs
from clipwrench.core.project import Project
from clipwrench.core.words import TOOL_WORDS, clean
from clipwrench.mcp.server import server
from clipwrench.tui.app import ClipWrench
from tests.client import SERVER, call, refused
from tests.client import connect as attach

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def text(app: ClipWrench, widget: str) -> str:
    return str(app.query_one(widget, Static).render())


async def until(app: ClipWrench, widget: str, words: str) -> None:
    for _ in range(100):
        if words in text(app, widget):
            return
        await anyio.sleep(0.1)
    raise AssertionError(f"{words!r} never appeared in {text(app, widget)!r}")


async def test_newcomer_connects_an_ai_and_watches_it(home: Path) -> None:
    app = ClipWrench()
    async with app.run_test(size=(100, 32)) as pilot:
        await until(app, "#status", "No AI has connected yet")
        assert app.query_one("#tabs", TabbedContent).active == "connect"
        assert "claude mcp add" in text(app, "#code")
        assert "Waiting" in text(app, "#waiting")
        async with attach(*SERVER) as client:
            await until(app, "#status", "Connected: ")
            assert "Go ahead" in text(app, "#waiting")
            await call(client, "project_create", name="Trip")
            assert "no project" in await refused(client, "project_open", project="Nope")
            await pilot.press("w")
            await anyio.sleep(2.5)
            assert app.query_one("#projects", DataTable).row_count == 1
            log = "\n".join(line.text for line in app.query_one("#log", RichLog).lines)
            assert "started a project" in log and "but: There is no project 'Nope'" in log
        await until(app, "#status", "No AI is connected right now")


async def test_a_job_is_cancelled_only_on_the_second_press(home: Path) -> None:
    Project.create("Trip")
    job_id = jobs.create("render", {"project": "Trip", "output": "Trip.mp4"}, "Trip")
    app = ClipWrench()
    async with app.run_test(size=(100, 32)) as pilot:
        await pilot.press("w")
        for _ in range(50):
            if app.query_one("#jobs", DataTable).row_count:
                break
            await anyio.sleep(0.1)
        await pilot.press("x")
        assert jobs.get(job_id)["cancel"] == 0
        await pilot.press("x")
        assert jobs.get(job_id)["cancel"] == 1


async def test_odd_names_do_not_break_the_screen(home: Path) -> None:
    Project.create("[red]x[/bold] \x1b[31m")
    activity.saw_client("[/]\x1b]0;evil\x07", "1", "stdio")
    activity.did("[/]", "timeline_edit", "\x1b[2J", "[/nope]", 0.1)
    app = ClipWrench()
    async with app.run_test(size=(80, 24)) as pilot:
        await until(app, "#status", "Connected: [/]")
        await pilot.press("w")
        await pilot.pause()
        assert "\x1b" not in text(app, "#status")


def test_every_tool_has_plain_words() -> None:
    assert {tool.name for tool in anyio.run(server.list_tools)} == set(TOOL_WORDS)


def test_a_broken_activity_list_never_stops_a_tool(home: Path) -> None:
    async def go() -> None:
        from clipwrench.core.jobs import database

        with database() as con:
            con.execute("DROP TABLE activity")
            con.execute("CREATE TABLE activity (id INTEGER PRIMARY KEY, other TEXT)")
        async with attach(*SERVER) as client:
            await call(client, "project_create", name="Trip")

    anyio.run(go)


def run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-m", "clipwrench.cli.main", *args],
                          capture_output=True, text=True, timeout=60)  # fmt: skip


def test_instructions_really_start_the_server(home: Path) -> None:
    """Take the JSON we tell people to paste and run what it says."""
    entry = json.loads(connect.app("other").text)["mcpServers"]["clipwrench"]

    async def go() -> None:
        async with attach(entry["command"], *entry["args"]) as client:
            assert "projects" in await call(client, "project_list")

    anyio.run(go)
    for one in connect.apps():
        shown = run("connect", one.key)
        assert shown.returncode == 0 and one.text in shown.stdout


def test_doctor_says_what_is_wrong(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    done = run("doctor", "--json")
    found = {check["name"]: check for check in json.loads(done.stdout)}
    assert done.returncode == 0 and found["Video encoding"]["status"] != "problem"
    monkeypatch.setenv("PATH", "/nowhere")
    broken = {check.name: check for check in health.checks()}
    assert broken["ffmpeg"].status == broken["Video encoding"].status == "problem"
    assert all(check.fix for check in broken.values() if check.status != "ok")


def test_render_command_waits_and_names_the_file(home: Path, footage: dict[str, Path]) -> None:
    project = Project.create("Trip")
    shutil.copy(next(iter(footage.values())), project.folder / "clip.mp4")
    project.scan()
    from pydantic import TypeAdapter

    from clipwrench.core.edits import Edit

    edit = {"op": "insert_clip", "media": "m1", "in": 0, "out": 30}
    project.edit(project.timeline().revision, [TypeAdapter(Edit).validate_python(edit)])
    done = run("render", "Trip")
    assert done.returncode == 0, done.stderr
    assert Path(done.stdout.strip()).is_file()
    assert "done" in run("jobs").stdout
    assert run("render", "Trip", "--size", "8k").returncode == 1
    project.add_edit("short", (360, 640), copy=True)
    done = run("render", "Trip/short", "--size", "1080p")
    assert done.returncode == 0, done.stderr
    assert Path(done.stdout.strip()) == project.output / "Trip-short-1080p.mp4"


def test_words() -> None:
    assert clean("a\x1b[31m\nb") == "a [31m b"


async def test_open_folder_works_for_an_edit_of_a_folder(
    home: Path, footage: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project.create("Trip")
    shutil.copy(next(iter(footage.values())), project.folder / "clip.mp4")
    project.scan()
    project.add_edit("short", (1080, 1920), copy=False)
    opened: list[Path] = []
    monkeypatch.setattr("clipwrench.tui.app.open_folder", lambda f: opened.append(f) or True)
    app = ClipWrench()
    async with app.run_test(size=(100, 32)) as pilot:
        await pilot.press("w")
        table = app.query_one("#projects", DataTable)
        for _ in range(50):
            if table.row_count == 2:
                break
            await anyio.sleep(0.1)
        table.move_cursor(row=1)
        assert app.chosen("projects") == "Trip/short"
        await pilot.press("o")
        for _ in range(50):
            if opened:
                break
            await anyio.sleep(0.1)
    assert [f.is_dir() and f.is_relative_to(project.folder) for f in opened] == [True]
