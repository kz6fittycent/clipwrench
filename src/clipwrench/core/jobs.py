"""Job records on disk, and starting a worker that outlives whoever asked for it."""

import contextlib
import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from clipwrench import APP_NAME
from clipwrench.core.errors import UserError
from clipwrench.core.paths import state_dir

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, params TEXT NOT NULL,
    status TEXT NOT NULL, progress REAL NOT NULL DEFAULT 0,
    project TEXT, attempts INTEGER NOT NULL DEFAULT 0,
    pid INTEGER, pid_start INTEGER, cancel INTEGER NOT NULL DEFAULT 0,
    result TEXT, error TEXT, created REAL NOT NULL, updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS clients (
    pid INTEGER NOT NULL, pid_start INTEGER, name TEXT NOT NULL, version TEXT NOT NULL,
    transport TEXT NOT NULL, first REAL NOT NULL, last REAL NOT NULL, PRIMARY KEY (pid, name)
);
CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY, time REAL NOT NULL, client TEXT NOT NULL, tool TEXT NOT NULL,
    project TEXT, problem TEXT, seconds REAL NOT NULL
);"""

FINISHED = ("done", "failed", "cancelled")
ACTIVE = ("queued", "running")
MAX_ATTEMPTS = 3  # a job that keeps crashing is not restarted by itself forever
MAX_ACTIVE = 20
START_GRACE = 30.0  # seconds a queued job may exist before its worker reports in


def _prepare(con: sqlite3.Connection) -> None:
    """The first switch to WAL does not wait for others, whatever the timeout says. The screen and
    an AI's server may both be first."""
    give_up = time.monotonic() + 10
    while True:
        try:
            con.execute("PRAGMA journal_mode=WAL")
            con.executescript(_SCHEMA)
            return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc) or time.monotonic() > give_up:
                raise
            time.sleep(0.02)


@contextmanager
def database() -> Iterator[sqlite3.Connection]:
    con = sqlite3.connect(state_dir() / f"{APP_NAME}.sqlite3", timeout=10)
    try:
        con.row_factory = sqlite3.Row
        _prepare(con)
        with con:
            yield con
    finally:
        con.close()


def log_path(job_id: str) -> Path:
    logs = state_dir() / "logs"
    logs.mkdir(exist_ok=True)
    return logs / f"{job_id}.log"


def process_start_time(pid: int) -> int | None:
    """Kernel start time, so a reused PID is never mistaken for our worker."""
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()
    except OSError:
        return None
    return None if fields[0] == "Z" else int(fields[19])


def create(kind: str, params: dict[str, Any], project: str | None = None) -> str:
    job_id = uuid.uuid4().hex[:12]
    now = time.time()
    with database() as con:
        con.execute(
            "INSERT INTO jobs (id, kind, params, project, status, created, updated)"
            " VALUES (?,?,?,?,?,?,?)",
            (job_id, kind, json.dumps(params), project, "queued", now, now),
        )
    return job_id


def update(job_id: str, **fields: Any) -> None:
    allowed = {"status", "progress", "pid", "pid_start", "cancel", "result", "error", "attempts"}
    if not fields.keys() <= allowed:
        raise ValueError(f"unknown job fields: {fields.keys() - allowed}")
    fields["updated"] = time.time()
    sets = ", ".join(f"{name}=?" for name in fields)
    with database() as con:
        con.execute(f"UPDATE jobs SET {sets} WHERE id=?", (*fields.values(), job_id))  # noqa: S608


def _with_real_status(row: sqlite3.Row) -> dict[str, Any]:
    """The database says what was last written; the kernel says whether it is still true."""
    job = dict(row)
    if job["status"] in ACTIVE:
        if job["pid"] is None:
            alive = time.time() - job["updated"] < START_GRACE
        else:
            alive = process_start_time(job["pid"]) == job["pid_start"]
        if not alive:
            job["status"] = "interrupted"
    return job


def get(job_id: str) -> dict[str, Any] | None:
    with database() as con:
        row = con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    return _with_real_status(row) if row else None


def recent(limit: int = 50, project: str | None = None) -> list[dict[str, Any]]:
    with database() as con:
        rows = con.execute(
            "SELECT * FROM jobs WHERE ?1 IS NULL OR project=?1 ORDER BY created DESC LIMIT ?2",
            (project, limit),
        ).fetchall()
    return [_with_real_status(row) for row in rows]


def params_of(job: dict[str, Any]) -> dict[str, Any]:
    params: dict[str, Any] = json.loads(job["params"])
    return params


def start(job_id: str) -> None:
    """Start, or restart, the worker of a job."""
    update(job_id, status="queued", pid=None, pid_start=None, cancel=0, error=None)
    spawn_worker(job_id)


def submit(kind: str, params: dict[str, Any], project: str) -> str:
    """Start a job, or join the same one if it is under way, or resume it if it was stopped."""
    jobs = recent(200)
    for job in jobs:
        if job["kind"] == kind and job["project"] == project and params_of(job) == params:
            if job["status"] in ACTIVE:
                return str(job["id"])
            if job["status"] == "interrupted":
                start(job["id"])
                return str(job["id"])
    if sum(job["status"] in ACTIVE for job in jobs) >= MAX_ACTIVE:
        raise UserError(f"{MAX_ACTIVE} jobs are already waiting.", "Let some finish, or cancel.")
    job_id = create(kind, params, project)
    start(job_id)
    return job_id


def resume_interrupted() -> list[str]:
    """Called when the app starts: carry on with whatever a crash or reboot stopped."""
    stopped = [job["id"] for job in recent(500)
               if job["status"] == "interrupted" and job["attempts"] < MAX_ATTEMPTS]  # fmt: skip
    for job_id in stopped:
        start(job_id)
    return stopped


def spawn_worker(job_id: str) -> int:
    """Start the worker in its own session with no pipe back to us."""
    with log_path(job_id).open("ab") as log:
        proc = subprocess.Popen(  # noqa: S603
            [sys.executable, "-m", "clipwrench.worker", job_id],
            stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            start_new_session=True, close_fds=True, cwd="/",
        )  # fmt: skip
    return proc.pid


def cancel(job_id: str) -> None:
    job = get(job_id)
    if job is None or job["status"] in FINISHED:
        return
    update(job_id, cancel=1)
    if job["status"] == "interrupted":
        update(job_id, status="cancelled")
    elif job["pid"] is not None:
        with contextlib.suppress(ProcessLookupError):  # it just finished by itself
            os.kill(job["pid"], signal.SIGTERM)
