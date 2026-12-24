"""Which AI is connected and what it did, for the person watching. Stays on this computer."""

import os
import sqlite3
import time
from dataclasses import dataclass

from clipwrench.core.jobs import database, process_start_time

KEEP = 2000  # lines of activity
RECENT = 120.0  # seconds; an HTTP client has no lasting connection, so recent use must do


@dataclass(frozen=True)
class Client:
    name: str
    version: str
    transport: str
    last: float
    connected: bool


@dataclass(frozen=True)
class Step:
    id: int
    time: float
    client: str
    tool: str
    project: str
    problem: str
    seconds: float


def saw_client(name: str, version: str, transport: str) -> None:
    pid, now = os.getpid(), time.time()
    with database() as con:
        con.execute("DELETE FROM clients WHERE last < ?", (now - 90 * 86400,))
        con.execute(
            "INSERT INTO clients VALUES (?,?,?,?,?,?,?) ON CONFLICT (pid, name) DO UPDATE SET"
            " pid_start=excluded.pid_start, version=excluded.version, last=excluded.last,"
            " transport=excluded.transport",
            (pid, process_start_time(pid), name[:60], version[:30], transport, now, now),
        )


def did(client: str, tool: str, project: str, problem: str, seconds: float) -> None:
    with database() as con:
        row = con.execute(
            "INSERT INTO activity (time, client, tool, project, problem, seconds)"
            " VALUES (?,?,?,?,?,?)",
            (time.time(), client[:60], tool[:60], project[:100], problem[:300], seconds),
        )
        con.execute("DELETE FROM activity WHERE id <= ?", ((row.lastrowid or 0) - KEEP,))


def _client(row: sqlite3.Row) -> Client:
    alive = row["pid_start"] is not None and process_start_time(row["pid"]) == row["pid_start"]
    if row["transport"] == "http":
        alive = alive and time.time() - row["last"] < RECENT
    return Client(row["name"], row["version"], row["transport"], row["last"], alive)


def clients() -> list[Client]:
    """Most recent first, each name once."""
    with database() as con:
        rows = con.execute("SELECT * FROM clients ORDER BY last DESC LIMIT 200").fetchall()
    found: dict[str, Client] = {}
    for client in map(_client, rows):
        if client.name not in found or (client.connected and not found[client.name].connected):
            found[client.name] = client
    return sorted(found.values(), key=lambda c: (not c.connected, -c.last))


def steps(after: int = 0, limit: int = 100) -> list[Step]:
    """Newest activity, oldest first."""
    with database() as con:
        rows = con.execute(
            "SELECT * FROM activity WHERE id > ? ORDER BY id DESC LIMIT ?", (after, limit)
        ).fetchall()
    return [Step(r["id"], r["time"], r["client"], r["tool"], r["project"] or "",
                 r["problem"] or "", r["seconds"]) for r in reversed(rows)]  # fmt: skip
