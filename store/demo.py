"""Fill a folder with made-up projects, so that the screenshots show no one's real videos.

usage: demo.py <media folder> [work]     "work" keeps an AI session open with a render going
"""

import subprocess
import sys
from pathlib import Path

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import Implementation

ROOT = Path(sys.argv[1])
SCREEN = StdioServerParameters(command=sys.executable, args=["-m", "clipwrench.cli.main", "mcp"],
                               env=None)  # fmt: skip
FILMS = {"garden-shed": (90, "3840x2160"), "lake-weekend": (90, "1920x1080"),
         "bike-brakes": (30, "640x360")}  # fmt: skip


def footage() -> None:
    for name, (seconds, size) in FILMS.items():
        folder = ROOT / name
        folder.mkdir(parents=True, exist_ok=True)
        if not (folder / "clip-1.mp4").exists():
            subprocess.run(
                ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=s={size}:r=30",
                 "-f", "lavfi", "-i", "sine=f=220:r=48000", "-t", str(seconds), "-c:v", "libx264",
                 "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(folder / "clip-1.mp4")],
                check=True)  # fmt: skip


async def edit(work: bool) -> None:
    import os

    SCREEN.env = dict(os.environ)
    who = Implementation(name="Claude Code", version="2")
    async with stdio_client(SCREEN) as (read, write):
        async with ClientSession(read, write, client_info=who) as c:
            await c.initialize()

            async def call(tool: str, **args: object) -> dict:
                result = await c.call_tool(tool, args)
                if result.is_error:
                    raise SystemExit(f"{tool}: {result.content[0].text}")
                return result.structured_content or {}

            async def cut(project: str, start: int, pieces: int, frames: int) -> None:
                await call("timeline_edit", project=project, expected_revision=start, edits=[
                    {"op": "insert_clip", "media": "m1", "in": n * frames, "out": (n + 1) * frames}
                    for n in range(pieces)])  # fmt: skip

            if not work:
                for name, pieces in (("bike-brakes", 5), ("lake-weekend", 14)):
                    await call("project_create", name=name)
                    await call("media_scan", project=name)
                    now = (await call("project_open", project=name))["revision"]
                    await cut(name, now, pieces, 180)
                    if name == "lake-weekend":
                        continue
                    job = await call("render_start", project=name)
                    while job["status"] in ("queued", "running"):
                        job = await call("job_status", job_id=job["job_id"], wait=20)
                short = await call("edit_create", project="bike-brakes", name="short-1",
                                   shape="vertical")  # fmt: skip
                await cut(short["project"], short["revision"], 3, 240)
                return
            await call("guide")
            name = "garden-shed"
            await call("project_create", name=name)
            await call("media_scan", project=name)
            await c.call_tool("view_contact_sheet", {"project": name, "source": "m1"})
            now = (await call("project_open", project=name))["revision"]
            await cut(name, now, 9, 300)
            await call("timeline_validate", project=name)
            await call("render_start", project=name)
            print("ready", flush=True)
            await anyio.sleep(60)


footage()
anyio.run(edit, "work" in sys.argv)
