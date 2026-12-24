"""Notes who is connected and which tools they use, so the terminal screen can show it."""

import re
import sqlite3
import time
from typing import Any

import anyio

from clipwrench.core import activity


class Watch:
    """Middleware. Whatever goes wrong here must never disturb a tool."""

    def __init__(self, transport: str) -> None:
        self.transport = transport
        self.noted: dict[str, float] = {}

    async def _quietly(self, function: Any, *args: Any) -> None:
        try:
            await anyio.to_thread.run_sync(function, *args)
        except (sqlite3.Error, OSError):
            return

    async def __call__(self, ctx: Any, call_next: Any) -> Any:
        params = ctx.params if isinstance(ctx.params, dict) else {}
        info = getattr(ctx.session.client_params, "client_info", None)
        name, version = getattr(info, "name", ""), getattr(info, "version", "")
        if ctx.method == "initialize":  # not on the session yet
            told = params.get("clientInfo") or {}
            name, version = str(told.get("name", "")), str(told.get("version", ""))
        name = name or "An AI app"
        if time.time() - self.noted.get(name, 0) > 20:
            self.noted[name] = time.time()
            await self._quietly(activity.saw_client, name, version, self.transport)
        if ctx.method != "tools/call":
            return await call_next(ctx)

        began = time.monotonic()
        arguments = params.get("arguments")
        project = str(arguments.get("project", "")) if isinstance(arguments, dict) else ""
        problem = "stopped"
        try:
            result = await call_next(ctx)
            problem = _problem(result)
            return result
        finally:
            spent = time.monotonic() - began
            with anyio.CancelScope(shield=True):
                await self._quietly(
                    activity.did, name, str(params.get("name", "?")), project, problem, spent
                )


def _problem(result: Any) -> str:
    data = result if isinstance(result, dict) else getattr(result, "__dict__", {})
    if not (data.get("is_error") or data.get("isError")):
        return ""
    for part in data.get("content") or []:
        text = part.get("text") if isinstance(part, dict) else getattr(part, "text", None)
        if text:
            return re.sub(r"^Error executing tool \w+:\s*", "", str(text))
    return "failed"
