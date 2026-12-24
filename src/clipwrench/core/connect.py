"""How to connect each AI app. A strict snap can't edit their settings, so we show what to do."""

import json
import os
import sys
from dataclasses import dataclass

from clipwrench import APP_NAME
from clipwrench.core.errors import UserError


@dataclass(frozen=True)
class App:
    key: str
    title: str
    say: str  # what to do with the text below
    text: str
    then: str
    tested: bool  # did we run this ourselves?


def command() -> list[str]:
    """How another program starts our MCP server."""
    if os.environ.get("SNAP"):
        return [f"/snap/bin/{os.environ.get('SNAP_INSTANCE_NAME', APP_NAME)}", "mcp"]
    return [sys.executable, "-m", "clipwrench.cli.main", "mcp"]


def apps() -> list[App]:
    run = command()
    line = " ".join(run)
    paste = "Open another terminal and paste this:"
    entry = {"command": run[0], "args": run[1:]}
    servers = json.dumps({"mcpServers": {APP_NAME: entry}}, indent=2)
    return [
        App("claude", "Claude Code", paste,
            f"claude mcp add --scope user {APP_NAME} -- {line}", "Then start: claude", False),
        App("codex", "Codex", paste,
            f"codex mcp add {APP_NAME} -- {line}", "Then start: codex", False),
        App("gemini", "Gemini CLI", paste,
            f"gemini mcp add --scope user {APP_NAME} {line}", "Then start: gemini", False),
        App("opencode", "OpenCode", paste,
            f"opencode mcp add {APP_NAME} -- {line}", "Then start: opencode", True),
        App("claude-desktop", "Claude Desktop",
            "Put this in ~/.config/Claude/claude_desktop_config.json. If the file already has "
            f'"mcpServers", add only the "{APP_NAME}" part to it:',
            servers, "Then quit Claude Desktop completely and open it again.", False),
        App("cursor", "Cursor",
            'Put this in ~/.cursor/mcp.json. If the file already has "mcpServers", add only the '
            f'"{APP_NAME}" part to it:', servers, "Then restart Cursor.", False),
        App("other", "Another app",
            "Look in the app's help for \"MCP server\". Most want this, or the command and its "
            "arguments:", servers, f"The command by itself: {line}", False),
    ]  # fmt: skip


def app(key: str) -> App:
    for candidate in apps():
        if candidate.key == key.lower():
            return candidate
    names = ", ".join(a.key for a in apps())
    raise UserError(f"There are no instructions for '{key}'.", f"Use one of: {names}.")
