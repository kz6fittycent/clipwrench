"""Lesson 6: a thumbnail once showed a part that had been thrown away."""

import json
from pathlib import Path

from clipwrench.core import analysis
from clipwrench.core.project import Project
from tests.client import connect, look
from tests.integration.test_effects import insert, picture, project_with
from tests.integration.test_render import edit


def said(project: Project, words: str, start: float) -> None:
    media = project.timeline().media["m1"]
    folder = project.work / "analysis"
    folder.mkdir(parents=True, exist_ok=True)
    timed = [[start + n * 0.3, start + n * 0.3 + 0.2, w] for n, w in enumerate(words.split())]
    analysis.cache_file(project, media, "transcript", "en").write_text(
        json.dumps({"language": "en", "aligned": True, "words": timed})
    )
    import numpy as np

    np.save(analysis.cache_file(project, media, "sound", "levels"), np.full(8000, -3000, np.int16))


def test_thumbnail_warns_about_a_rejected_attempt(home: Path) -> None:
    import anyio

    project = project_with(picture("testsrc2=s=640x360:r=30", home / "a.mp4", 40))
    edit(project, insert(0, 1200))
    said(project, "this bracket was my first attempt and it didn't fit", 2)

    async def go() -> None:
        async with connect() as c:
            texts, images = await look(
                c, "thumbnail_create", project="test", frame=90, lines=["DONE"]
            )
            about = json.loads(texts[0])
            assert "first attempt" in about["said_around"] and "rejected" in about["warning"]
            assert images[0][:2] == b"\xff\xd8" and (project.folder / about["file"]).exists()
            texts, _ = await look(c, "thumbnail_create", project="test", frame=1100)
            assert "warning" not in json.loads(texts[0])

    anyio.run(go)
