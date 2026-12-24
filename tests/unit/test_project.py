from pathlib import Path

import pytest
from pydantic import TypeAdapter

from clipwrench.core.edits import Edit
from clipwrench.core.errors import ConflictError, UserError
from clipwrench.core.probe import probe
from clipwrench.core.project import Project
from tests.conftest import ffmpeg

EDITS = TypeAdapter(list[Edit])


@pytest.fixture
def project(home: Path) -> Project:
    p = Project.create("Garden shed")
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x240:r=25:d=2", str(p.folder / "a.mp4"))
    p.add_media(1, "a.mp4")
    return p


def insert(out: int) -> list[Edit]:
    return EDITS.validate_python([{"op": "insert_clip", "media": "m1", "in": 0, "out": out}])


def test_adopts_first_video_format(project: Project) -> None:
    fmt = project.timeline().format
    assert (fmt.width, fmt.height, fmt.fps, fmt.auto) == (320, 240, (25, 1), False)


def test_stale_revision_is_refused(project: Project) -> None:
    project.edit(2, insert(10))
    with pytest.raises(ConflictError, match="revision 3, not 2"):
        project.edit(2, insert(20))
    assert len(project.timeline().video) == 1


def test_undo_redo_snapshot_diff(project: Project) -> None:
    project.edit(2, insert(10))
    project.snapshot("rough cut")
    project.edit(3, insert(20))
    assert [c.out for c in project.undo(4).video] == [10]
    assert [c.out for c in project.redo(5).video] == [10, 20]
    assert [c.out for c in project.undo(6).video] == [10]
    assert [c.out for c in project.undo(7).video] == []
    assert [c.out for c in project.redo(8).video] == [10]
    changed = project.edit(9, insert(5))
    assert (changed.revision, changed.history.redo) == (10, [])
    assert changed.video[-1].id not in ("c2", "c3")  # IDs are never reused
    with pytest.raises(UserError, match="nothing to redo"):
        project.redo(10)
    assert [c.out for c in project.restore(10, "rough cut").video] == [10]
    assert project.diff(10, 11) == [f"removed clip {changed.video[-1].id}"]


@pytest.mark.parametrize("name", ["../secret.mp4", "/etc/passwd", "link.mp4", "missing.mp4", ""])
def test_media_must_be_inside_the_project(project: Project, home: Path, name: str) -> None:
    outside = home / "media" / "secret.mp4"
    outside.write_bytes(b"x")
    (project.folder / "link.mp4").symlink_to(outside)
    with pytest.raises(UserError, match="not a file in this project"):
        project.add_media(2, name)
    assert project.files() == ["a.mp4"]


@pytest.mark.parametrize("name", ["..", "../x", "/etc", ".hidden", "a/b", ""])
def test_project_ids_cannot_escape(name: str) -> None:
    with pytest.raises(UserError):
        Project.open(name)


def test_hostile_file_names_are_only_names(project: Project) -> None:
    name = "a'; $(touch pwned) -y | concat:b ,[0]\n.mp4"
    (project.folder / "a.mp4").rename(project.folder / name)
    _, media_id = project.add_media(2, name)
    assert project.timeline().media[media_id].path == name


def test_probe_rotation_rate_and_junk(project: Project, home: Path) -> None:
    turned = home / "turned.mp4"
    ffmpeg(
        "-display_rotation", "90", "-i", str(project.folder / "a.mp4"), "-c", "copy", str(turned)
    )
    info = probe(turned)
    assert (info.width, info.height, info.rate) == (240, 320, 25)
    uneven = home / "uneven.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=4,select='not(eq(mod(n,7),3))'",
           "-fps_mode", "passthrough", str(uneven))  # fmt: skip
    assert probe(uneven).variable_rate and not info.variable_rate
    junk = home / "junk.mp4"
    junk.write_bytes(b"not a video")
    with pytest.raises(UserError, match="can't be read"):
        probe(junk)


def test_pacing_default_and_per_project(monkeypatch: pytest.MonkeyPatch) -> None:
    from clipwrench.cli.main import main

    def run(*args: str) -> int:
        monkeypatch.setattr("sys.argv", ["clipwrench", "pacing", *args])
        return main()

    assert Project.create("a").timeline().pacing == "relaxed"
    assert run("brisk") == 0 and run() == 0
    assert Project.create("b").timeline().pacing == "brisk"
    assert run("tight", "a") == 0
    assert Project.open("a").timeline().pacing == "tight"
    assert "pacing relaxed -> tight" in Project.open("a").diff(1, 2)
    assert run("hasty") == 1 and run("tight", "nope") == 1
    Project.open("a").undo(2)
    assert Project.open("a").timeline().pacing == "relaxed"
