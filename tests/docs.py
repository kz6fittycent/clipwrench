"""Writes docs/TOOLS.md from the live tool schemas: python -m tests.docs"""

from pathlib import Path
from typing import Any

import anyio

from clipwrench.mcp.server import server


def _type(schema: dict[str, Any]) -> str:
    if "enum" in schema:
        return " or ".join(f"`{v}`" for v in schema["enum"])
    if "anyOf" in schema:
        return " or ".join(_type(s) for s in schema["anyOf"] if s.get("type") != "null")
    if schema.get("type") == "array":
        return f"list of {_type(schema['items'])}"
    if "oneOf" in schema or "discriminator" in schema:
        return "edit (see below)"
    return str(schema.get("type", "value"))


def _limits(schema: dict[str, Any]) -> str:
    low, high = schema.get("minimum"), schema.get("maximum")
    return f" ({low} to {high})" if low is not None and high is not None else ""


def _row(name: str, schema: dict[str, Any], required: bool) -> str:
    default = "required" if required else f"default `{schema.get('default')!r}`"
    text = schema.get("description", "")
    return f"- `{name}`: {_type(schema)}{_limits(schema)}, {default}. {text}".rstrip()


def tools_page() -> str:
    tools = sorted(anyio.run(server.list_tools), key=lambda t: t.name)
    lines = ["# Tools", "", "Generated from the server's own schemas by `python -m tests.docs`."]
    edits: dict[str, Any] = {}
    for tool in tools:
        hints = tool.annotations
        assert hints is not None
        kind = "Only reads." if hints.read_only_hint else "Makes changes."
        kind += " Uses the internet." if hints.open_world_hint else ""
        text = " ".join((tool.description or "").split())
        lines += ["", f"## {tool.name}", "", text, "", f"*{kind}*", ""]
        needed = tool.input_schema.get("required", [])
        lines += [_row(n, s, n in needed) for n, s in tool.input_schema["properties"].items()]
        edits.update(tool.input_schema.get("$defs", {}))
    look = edits["Look"]
    lines += ["", "# The look of a thumbnail", "", look["description"], ""]
    lines += [_row(n, s, False) for n, s in look["properties"].items()]
    lines += ["", "# Edits for timeline_edit"]
    for schema in edits.values():
        op = schema["properties"].get("op", {}).get("const")
        if op:
            lines += ["", f"## {op}", ""]
            needed = schema.get("required", [])
            lines += [_row(n, s, n in needed) for n, s in schema["properties"].items() if n != "op"]
    return "\n".join(line.rstrip() for line in lines) + "\n"


if __name__ == "__main__":
    (Path(__file__).parents[1] / "docs/TOOLS.md").write_text(tools_page())
