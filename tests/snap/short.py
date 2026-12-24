"""A vertical short with captions through the installed snap, from one clip with speech.

usage: short.py <project folder under ~/Videos/ClipWrench> <where to save the picture>
"""

import json
import sys
import time
from pathlib import Path

import anyio

sys.path.insert(0, str(Path(__file__).parents[2]))
from tests.client import call, connect, look

NAME, PICTURES = sys.argv[1], Path(sys.argv[2])


async def go() -> None:
    async with connect("/snap/bin/clipwrench", "mcp") as c:

        async def finished(job: dict) -> dict:
            while job.get("status") in ("queued", "running"):
                job = await call(c, "job_status", job_id=job["job_id"], wait=40)
            assert job.get("status", "done") == "done", job
            return job

        known = await call(c, "project_list")
        if NAME not in [p["id"] for p in known["projects"]]:
            await call(c, "project_create", project=NAME)
        files = (await call(c, "media_scan", project=NAME))["files"]
        clip = next(f for f in files if f["file"].lower().endswith((".mov", ".mp4")))
        await finished(await call(c, "transcribe", project=NAME, media=clip["media"]))
        read = await call(c, "transcript_read", project=NAME, media=clip["media"])
        phrases = read["phrases"][:3]
        made = await call(c, "edit_create", project=NAME, name=f"short-{int(time.time())}",
                          shape="vertical")  # fmt: skip
        short = made["project"]
        await call(c, "timeline_edit", project=short, expected_revision=made["revision"], edits=[
            *({"op": "insert_clip", "media": clip["media"], "in": p["in"], "out": p["out"]}
              for p in phrases), {"op": "show_captions"}])  # fmt: skip
        job = await finished(await call(c, "render_start", project=short))
        result = job["result"]
        file = "output/" + Path(result["output"]).name
        print(result["encoder"], result["frames"], "frames, warnings", result["warnings"])
        while True:
            texts, images = await look(c, "review", project=short, file=file, wait=40)
            report = json.loads(texts[0])
            if "findings" in report:
                break
        print({k: report[k] for k in ("problems", "to_check", "cuts_listened_to", "not_checked")})
        assert report["problems"] == 0 and not report["not_checked"], report
        print("said:", " ".join(p["text"] for p in phrases)[:300])
        (PICTURES / "short-review.jpg").write_bytes(images[0])
        shown = [phrases[0]["out"] - phrases[0]["in"] - 40]
        _, images = await look(c, "view_frames", project=short, source="timeline", frames=shown)
        (PICTURES / "short-frame.jpg").write_bytes(images[0])


anyio.run(go)
