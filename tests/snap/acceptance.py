"""Acceptance through the installed snap: footage folder to finished file, MCP only.

usage: acceptance.py <project folder under ~/Videos/ClipWrench> <where to save the pictures>
"""

import os
import sys
import time
from pathlib import Path

import anyio

sys.path.insert(0, str(Path(__file__).parents[2]))
from tests.client import call, connect, look, refused

NAME, PICTURES = sys.argv[1], Path(sys.argv[2])
SNAP = ("/snap/bin/clipwrench", "mcp")
began = time.perf_counter()


def say(text: str) -> None:
    print(f"[{time.perf_counter() - began:5.1f}s] {text}", flush=True)


async def finish(client, tool: str, **args) -> dict:
    """Call an analysis tool the way a model would: again, until it is done."""
    while True:
        result = await call(client, tool, project=NAME, wait=40, **args)
        if result["status"] == "done":
            return result
        say(f"  {tool} {result['status']} {result['progress']:.0%}")


async def first_client() -> str:
    async with connect(*SNAP) as c:
        say(f"connected, protocol {c.protocol_version}, {len((await c.list_tools()).tools)} tools")
        waiting = (await call(c, "project_list"))["folders_without_a_project"]
        assert NAME in waiting, waiting
        await call(c, "project_create", name=NAME)
        scan = await call(c, "media_scan", project=NAME)
        say(f"scan: format {scan['format']}")
        for f in scan["files"]:
            say(f"  {f['media']} {f['file']} {f.get('length')} {f.get('problem', '')}")
        videos = [f["media"] for f in scan["files"] if f.get("video") and f["media"]]
        for source in videos:
            _, (sheet,) = await look(c, "view_contact_sheet", project=NAME, source=source, count=20)
            (PICTURES / f"{source}.jpg").write_bytes(sheet)
            say(f"contact sheet {source}: {len(sheet) // 1024} KB")
        say("first transcribe: " + await _transcribe_or_ask(c, videos[0]))
        chosen = []
        for source in videos:
            done = await finish(c, "transcribe", media=source, allow_download=True)
            read = await call(c, "transcript_read", project=NAME, media=source)
            clean = [p for p in read["phrases"] if "tight" not in p and p["out"] - p["in"] > 60]
            say(
                f"{source}: {done['words']} words, {read['total']} phrases, {len(clean)} long and clean"  # noqa: E501
            )
            chosen += [(source, p) for p in clean[:4]]
        quiet = await finish(c, "find_silence", media=videos[0])
        fillers = len(quiet.get("possible_fillers", []))
        say(f"silences {quiet['silences_total']}, possible fillers {fillers}")
        sound = await finish(c, "analyze_audio", media=videos[0])
        say(f"loudness {sound['integrated_lufs']} LUFS, peak {sound['true_peak_dbtp']} dBTP")
        edits = [
            {"op": "insert_clip", "media": m, "in": p["in"], "out": p["out"]} for m, p in chosen
        ]
        done = await call(
            c, "timeline_edit", project=NAME, expected_revision=scan["revision"], edits=edits
        )
        check = await call(c, "timeline_validate", project=NAME)
        assert check["ready"], check
        say(f"timeline: {done['clips']} clips, {done['length_frames']} frames")
        for clip in (await call(c, "timeline_get", project=NAME))["video"]:
            say(f"  {clip['id']} at {clip['at']}: {clip['says'][:70]}")
        preview = await finish(c, "preview_render", end=300)
        say(f"preview: {preview['result']['frames']} frames")
        say("escape refused: " + (await refused(c, "view_frames", project=NAME,
                                                source="../../.bashrc", frames=[0]))[:90])  # fmt: skip  # noqa: E501
        job = await call(c, "render_start", project=NAME, file_name="finished.mp4")
        say(f"render started: {job['job_id']} {job['status']}")
        return job["job_id"]


async def _transcribe_or_ask(c, media: str) -> str:
    result = await c.call_tool("transcribe", {"project": NAME, "media": media, "wait": 0})
    return result.content[0].text[:230]


async def second_client(job_id: str) -> None:
    async with connect(*SNAP, mode="legacy") as c:
        say(f"new client, protocol {c.protocol_version}")
        while (job := await call(c, "job_status", job_id=job_id, wait=40))["progress"] < 1:
            say(f"  render {job['progress']:.0%}")
        assert job["status"] == "done", job
        result = job["result"]
        say(f"done: {result['frames']} frames, video {result['video_seconds']} s, "
            f"audio {result['audio_seconds']} s, {result['encoder']}, "
            f"warnings {result['warnings']}")  # fmt: skip
        assert result["frames"] == (await call(c, "timeline_get", project=NAME))["length_frames"]
        _, (sheet,) = await look(
            c, "view_contact_sheet", project=NAME, source="output/finished.mp4"
        )
        (PICTURES / "finished.jpg").write_bytes(sheet)


os.environ.pop("SNAP_USER_COMMON", None)
second = anyio.run(first_client)
anyio.run(second_client, second)
