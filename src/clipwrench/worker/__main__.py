"""The detached worker: one process per job, one heavy job at a time."""

import fcntl
import json
import os
import signal
import sys
import time
from types import FrameType
from typing import Any

from clipwrench.core import jobs
from clipwrench.core.errors import UserError
from clipwrench.core.paths import state_dir
from clipwrench.core.project import Project
from clipwrench.worker.analyze import analyze
from clipwrench.worker.process import Cancelled
from clipwrench.worker.render import render


def _on_term(_signum: int, _frame: FrameType | None) -> None:
    raise Cancelled


def _run(job: dict[str, Any]) -> dict[str, Any]:
    params = json.loads(job["params"])
    last = 0.0

    def progress(share: float) -> None:
        nonlocal last
        if time.monotonic() - last >= 0.25:
            last = time.monotonic()
            jobs.update(job["id"], progress=share)

    project = Project.open(params["project"])
    log = jobs.log_path(job["id"])
    if job["kind"] == "render":
        span = params.get("span")
        part = (span[0], span[1]) if span else None
        preview = params.get("preview", False)
        return render(project, params["revision"], params["output"], log, progress, preview, part,
                      params.get("preset", "source"))  # fmt: skip
    if job["kind"] in ("sound", "scenes", "transcript", "vocals"):
        return analyze(job["kind"], project, params, log, progress)
    if job["kind"] == "review":
        from clipwrench.worker.review import review

        return review(project, params["output"], log, progress)
    raise UserError(f"Unknown kind of job '{job['kind']}'.", "Update the app.")


def main() -> int:
    job_id = sys.argv[1]
    signal.signal(signal.SIGTERM, _on_term)
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    locks = state_dir() / "locks"
    locks.mkdir(exist_ok=True)
    job = jobs.get(job_id)
    # Reading sound is quick, so it doesn't wait behind a long render.
    lane = "light" if job and job["kind"] == "sound" else "heavy"
    with (locks / f"{job_id}.lock").open("w") as mine, (locks / f"{lane}.lock").open("w") as heavy:
        try:
            fcntl.flock(mine, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0  # another worker already has this job
        job = jobs.get(job_id)
        if job is None or job["status"] in jobs.FINISHED:
            return 0
        pid = os.getpid()
        jobs.update(job_id, pid=pid, pid_start=jobs.process_start_time(pid))
        try:
            fcntl.flock(heavy, fcntl.LOCK_EX)  # wait for our turn, still "queued"
            if job["cancel"]:
                raise Cancelled
            jobs.update(job_id, status="running", attempts=job["attempts"] + 1)
            result = _run(job)
        except Cancelled:
            jobs.update(job_id, status="cancelled")
        except UserError as exc:
            jobs.update(job_id, status="failed", error=str(exc))
        except Exception as exc:
            log = jobs.log_path(job_id)
            message = UserError(f"Something unexpected went wrong ({type(exc).__name__}).",
                                "Please report this with the log.", log=str(log))  # fmt: skip
            jobs.update(job_id, status="failed", error=str(message))
            raise
        else:
            jobs.update(job_id, status="done", progress=1.0, result=json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
