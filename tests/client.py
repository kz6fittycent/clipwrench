"""A real MCP client talking to the server over stdio."""

import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import anyio
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

SERVER = (sys.executable, "-m", "clipwrench.cli.main", "mcp")


@asynccontextmanager
async def connect(*command: str, mode: str = "auto") -> AsyncIterator[Client]:
    command = command or SERVER
    params = StdioServerParameters(command=command[0], args=list(command[1:]), env=dict(os.environ))
    async with Client(stdio_client(params), mode=mode) as client:
        yield client


async def call(client: Client, tool: str, **args: Any) -> dict[str, Any]:
    result = await client.call_tool(tool, args)
    assert not result.is_error, (tool, result.content[0].text)
    assert result.structured_content is not None, tool
    return result.structured_content


async def look(client: Client, tool: str, **args: Any) -> tuple[list[str], list[bytes]]:
    import base64

    result = await client.call_tool(tool, args)
    assert not result.is_error, (tool, result.content[0].text)
    assert result.structured_content is None  # an image must not be sent twice
    texts = [c.text for c in result.content if c.type == "text"]
    return texts, [base64.b64decode(c.data) for c in result.content if c.type == "image"]


async def refused(client: Client, tool: str, **args: Any) -> str:
    result = await client.call_tool(tool, args)
    assert result.is_error, (tool, result)
    return str(result.content[0].text)


async def finish(client: Client, tool: str, **args: Any) -> dict[str, Any]:
    """Ask again until the job is over, however slow the machine is."""
    with anyio.fail_after(300):
        while True:
            result = await call(client, tool, wait=20, **args)
            if result["status"] not in ("queued", "running"):
                return result
