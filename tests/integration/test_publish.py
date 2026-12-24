"""One folder with all that goes with a video, true to the file that was rendered."""

from pathlib import Path

import anyio
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from clipwrench.core import publish
from clipwrench.core.errors import UserError
from clipwrench.core.project import Project
from clipwrench.mcp.tools_publish import publish_kit, thumbnail_create
from tests.client import call, connect
from tests.integration.test_effects import insert, picture, project_with
from tests.integration.test_render import edit, run
from tests.integration.test_thumbnail import said


@pytest.fixture
def done(home: Path) -> Project:
    project = project_with(picture("testsrc2=s=640x360:r=30", home / "a.mp4", 40))
    edit(project, insert(0, 1200))
    edit(project, *({"op": "add_marker", "frame": f, "label": n}
                    for f, n in ((0, "Problem"), (400, "Repair"), (800, "Result"))))  # fmt: skip
    said(project, "the old pump was broken so here is the new one", 2)
    run(project)
    return project


def test_a_kit_has_everything(done: Project) -> None:
    thumbnail_create("test", 60)
    kit = publish_kit("test", " A new pump ", "What I did.\r\n\r\nParts.",
                      ["#pump", "fuel pump", "Pump", "a, b"], "New pump! #diy")  # fmt: skip
    folder = done.folder / kit["folder"]
    assert kit["video"] == "output/out.mp4" and kit["left_out"] == []
    read = {f.name: f.read_bytes() for f in folder.iterdir()}
    assert sorted(read) == kit["files"]
    assert read["title.txt"] == b"A new pump\n" and read["tags.txt"] == b"pump, fuel pump, a b\n"
    text = read["description.txt"].decode()
    assert text == "What I did.\n\nParts.\n\n0:00 Problem\n0:13 Repair\n0:27 Result\n"
    assert b"the old pump was broken" in read["captions.srt"].replace(b"\n", b" ")
    assert read["thumbnail.jpg"] == (done.output / "test-thumbnail.jpg").read_bytes()


def test_a_kit_belongs_to_the_file_not_to_the_timeline(done: Project) -> None:
    edit(done, {"op": "adjust_clip", "id": done.timeline().video[0].id, "speed": 4})
    kit = publish_kit("test", "Title", "Text")
    folder = done.folder / kit["folder"]
    assert "changed since" in kit["warning"] and kit["chapters_added"]
    assert "00:00:02,000 -->" in (folder / "captions.srt").read_text()
    assert kit["left_out"] == ["tags.txt", "short caption.txt", "thumbnail.jpg"]


def test_what_was_left_out_does_not_linger(done: Project) -> None:
    publish_kit("test", "Title", "Text", ["one"])
    kit = publish_kit("test", "Title", "Text")
    assert "tags.txt" not in kit["files"]


@pytest.mark.parametrize(
    "title, description, tags, caption, says",
    [
        ("x" * 101, "", [], "", "101 characters"),
        ("a <b>", "", [], "", "< or >"),
        ("", "", [], "", "one line"),
        ("ok", "é" * 2501, [], "", "5002 bytes"),
        ("ok", "", [f"tag number {n}" for n in range(40)], "", "tags add up"),
        ("ok", "", [], "😀" * 1101, "2202 characters"),
    ],
)
def test_limits(title: str, description: str, tags: list[str], caption: str, says: str) -> None:
    with pytest.raises(UserError, match=says):
        publish.check(title, description, tags, caption)


def test_thumbnail_must_come_from_the_output_folder(done: Project) -> None:
    (done.folder / "secret.jpg").write_bytes(b"x")
    for name in ("../secret.jpg", "/etc/passwd", ".hidden.jpg", "nothing.jpg"):
        with pytest.raises(ToolError, match="thumbnail"):
            publish_kit("test", "Title", "Text", thumbnail=name)


def test_over_mcp(done: Project) -> None:
    async def go() -> None:
        async with connect() as c:
            kit = await call(c, "publish_kit", project="test", title="T", description="D")
            assert kit["folder"] == "output/out - publish"

    anyio.run(go)
