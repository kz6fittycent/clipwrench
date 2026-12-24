"""Phase 3 through the installed snap, on the project that acceptance.py left behind.

usage: effects.py <project folder under ~/Videos/ClipWrench> <where to save the pictures>
"""

import json
import os
import sys
import time
from pathlib import Path

import anyio

sys.path.insert(0, str(Path(__file__).parents[2]))
from tests.client import call, connect, look

NAME, PICTURES = sys.argv[1], Path(sys.argv[2])
SNAP = ("/snap/bin/clipwrench", "mcp")
began = time.perf_counter()


def say(text: str) -> None:
    print(f"[{time.perf_counter() - began:5.1f}s] {text}", flush=True)


async def go() -> None:
    async with connect(*SNAP) as c:

        async def edit(*edits: dict) -> dict:
            now = (await call(c, "project_open", project=NAME))["revision"]
            return await call(c, "timeline_edit", project=NAME, expected_revision=now,
                              edits=list(edits))  # fmt: skip

        async def rendered(**args: str) -> dict:
            job = await call(c, "render_start", project=NAME, **args)
            while job["status"] in ("queued", "running"):
                job = await call(c, "job_status", job_id=job["job_id"], wait=40)
                say(f"  render {job['progress']:.0%}")
            assert job["status"] == "done", job
            return job["result"]

        async def reviewed(file: str) -> dict:
            while True:
                texts, images = await look(c, "review", project=NAME, file=file, wait=40)
                report = json.loads(texts[0])
                if "findings" in report:
                    (PICTURES / f"review-{Path(file).stem}.jpg").write_bytes(images[0])
                    return report
                assert report["status"] in ("queued", "running"), report

        scan = await call(c, "media_scan", project=NAME)
        song = next(f for f in scan["files"] if f["file"].startswith("song."))
        got = await call(c, "timeline_get", project=NAME)
        for clip in got["video"][3:]:
            await edit({"op": "remove", "id": clip["id"]})
        old = [t["id"] for t in [*got["titles"], *got["music"]]]
        for item in old:  # so that this can run twice
            await edit({"op": "remove", "id": item})
        a, b, d = (v["id"] for v in got["video"][:3])
        length = (await call(c, "timeline_get", project=NAME))["length_frames"]
        second = got["video"][1]["at"]
        await edit(
            {"op": "add_title", "start": 30, "frames": 150, "fade": 20,
             "lines": ["It's 100% done:", "Été 日本 שלום 🔧"]},
            {"op": "add_title", "start": second + 30, "frames": 150, "style": "lower_third",
             "lines": ["The old tank", "leaking since 1998"]},
            {"op": "adjust_clip", "id": a, "stabilize": True, "fade_in": 30},
            {"op": "adjust_clip", "id": b, "dissolve": 20, "color": {"saturation": 1.2}},
            {"op": "adjust_clip", "id": d, "zoom": {"scale": 1.3}, "fade_out": 30},
            {"op": "clear_blur", "id": d},
            {"op": "blur_region", "id": d, "at": got["video"][2]["in"] + 60, "x": 0.38, "y": 0.25,
             "w": 0.2, "h": 0.36},
            {"op": "add_music", "media": song["media"], "out": min(song["frames"], length),
             "gain_db": -14, "duck_db": 8, "fade_out": 60},
            {"op": "add_marker", "frame": 0, "label": "Start"},
        )  # fmt: skip
        result = await rendered(file_name="effects.mp4")
        say(f"{result['encoder']}, {result['frames']} frames, sound {result['sound']}")
        for line in result["warnings"]:
            say(f"  warning: {line}")
        report = await reviewed("output/effects.mp4")
        say(
            f"review: {report['problems']} problems, {report['to_check']} to check, "
            f"{report['cuts_listened_to']} cuts heard, not checked {report['not_checked']}"
        )
        for f in report["findings"]:
            say(f"  {f['severity']}: {f['what']}")

        # Plant two faults: a torn word, and music as loud as the speech.
        read = await call(c, "transcript_read", project=NAME, media=got["video"][0]["media"],
                          words=True, limit=20)  # fmt: skip
        begin, end = got["video"][0]["in"], got["video"][0]["out"]
        words = [w for p in read["phrases"] for w in p["words"] if begin + 60 < w[0] < end - 30]
        longest = max(words, key=lambda w: w[1] - w[0])
        music = (await call(c, "timeline_get", project=NAME))["music"][0]["id"]
        done = await edit(
            {"op": "trim_clip", "id": a, "out": (longest[0] + longest[1]) // 2},
            {"op": "set_gain", "id": music, "gain_db": 0},
        )
        say(f"planted a cut inside '{longest[2]}': edit warned {len(done.get('warnings', []))}x")
        await rendered(file_name="faulty.mp4")
        report = await reviewed("output/faulty.mp4")
        for f in report["findings"]:
            say(f"  {f['severity']}: {f['what']} -> {f['fix']}")
        found = {f["check"] for f in report["findings"] if f["severity"] == "problem"}
        assert {"clipped word", "music"} <= found, found
        await call(c, "timeline_history", project=NAME, action="undo",
                   expected_revision=done["revision"])  # fmt: skip

        await edit(
            {"op": "set_dynamic_range", "hdr": "HLG"}, {"op": "adjust_clip", "id": b, "color": {}}
        )
        result = await rendered(file_name="hdr.mp4")
        say(f"HDR: {result['encoder']}, {result['frames']} frames")
        await edit({"op": "set_dynamic_range", "hdr": None})
        result = await rendered(file_name="tall.mp4", preset="vertical")
        say(f"vertical: {result['encoder']}, {result['frames']} frames")
        texts, images = await look(c, "thumbnail_create", project=NAME, frame=second + 60,
                                   lines=["NEW TANK!"])  # fmt: skip
        (PICTURES / "thumbnail.jpg").write_bytes(images[0])
        say(f"thumbnail: {texts[0][:300]}")
        texts = await call(c, "captions_export", project=NAME)
        say(f"captions: {texts['captions']} in {texts['files']}")
        for kind in ("mlt", "otio"):
            say(str(await call(c, "project_export", project=NAME, format=kind)))
        _, images = await look(c, "view_frames", project=NAME, source="timeline",
                               frames=[90, second + 10, second + 100])  # fmt: skip
        for n, image in enumerate(images):
            (PICTURES / f"frame{n}.jpg").write_bytes(image)


os.environ.pop("SNAP_USER_COMMON", None)
anyio.run(go)
