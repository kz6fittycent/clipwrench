"""Crash and resume inside the installed snap. Run it with tests/snap/resume.sh."""

import json
import os
import signal
import sys
import time

from pydantic import TypeAdapter

from clipwrench.core import jobs
from clipwrench.core.edits import Edit
from clipwrench.core.project import Project
from clipwrench.core.renders import start_render

name, pieces_before_kill = sys.argv[1], int(sys.argv[2])
project = Project.create(name)
for file in project.files():
    project.add_media(project.timeline().revision, file)
t = project.timeline()
media = [(m, info.frames(t.format)) for m, info in t.media.items() if info.has_video]
clips = []
for i in range(20):
    m, available = media[i % len(media)]
    length = 30 + (i * 17) % 61
    start = (37 * i + 11) % (available - length)
    clips.append({"op": "insert_clip", "media": m, "in": start, "out": start + length})
project.edit(t.revision, TypeAdapter(list[Edit]).validate_python(clips))
t = project.timeline()
print(f"{t.format.width}x{t.format.height} at {t.format.rate}, 20 clips, {t.frames} frames")

job_id, began = start_render(project), time.monotonic()
while len(list((project.work / "cache").glob("[!p]*.mp4"))) < pieces_before_kill:
    assert jobs.get(job_id)["status"] in jobs.ACTIVE, jobs.get(job_id)
    time.sleep(0.05)
os.kill(jobs.get(job_id)["pid"], signal.SIGKILL)
time.sleep(0.5)
print("worker killed:", jobs.get(job_id)["status"])
assert jobs.resume_interrupted() == [job_id]
while (job := jobs.get(job_id))["status"] in jobs.ACTIVE:
    time.sleep(0.1)
assert job["status"] == "done", job
result = json.loads(job["result"])
print(
    json.dumps(result),
    f"\n{t.frames / float(t.format.rate) / (time.monotonic() - began):.2f}x real time",
)
assert result["frames"] == t.frames and result["pieces_reused"] >= pieces_before_kill
assert abs(result["audio_seconds"] - result["video_seconds"]) <= 1 / t.format.rate
