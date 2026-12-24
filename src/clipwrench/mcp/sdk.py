"""The only module that imports the MCP SDK. Spec and SDK changes are handled here."""

from typing import TYPE_CHECKING, Any

from mcp.server import MCPServer
from mcp.server.mcpserver import Image
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent, ToolAnnotations

if TYPE_CHECKING:
    from mcp.server.transport_security import TransportSecuritySettings

__all__ = [
    "Image",
    "MCPServer",
    "ToolAnnotations",
    "ToolError",
    "TransportSecuritySettings",
    "refusal",
]


def refusal(text: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=True)


def __getattr__(name: str) -> Any:
    if name == "TransportSecuritySettings":  # only HTTP needs it, and it pulls in Starlette
        from mcp.server.transport_security import TransportSecuritySettings

        return TransportSecuritySettings
    raise AttributeError(name)
