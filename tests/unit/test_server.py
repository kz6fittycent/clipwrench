"""What the server promises before any tool runs."""

import json
import re
import subprocess
import sys
from pathlib import Path

import anyio

from clipwrench import __version__
from clipwrench.mcp.app import GUIDE
from clipwrench.mcp.server import server
from tests.docs import tools_page

TOOLS = anyio.run(server.list_tools)
HEAVY = "numpy onnxruntime faster_whisper ctranslate2 huggingface_hub av cv2 textual".split()


def test_starting_loads_nothing_heavy() -> None:
    code = "import sys, clipwrench.mcp.server; print(*sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    loaded = {name.split(".")[0] for name in out.stdout.split()}
    assert loaded.isdisjoint(HEAVY), loaded.intersection(HEAVY)


def test_every_tool_is_described_and_annotated() -> None:
    assert 15 <= len(TOOLS) <= 30
    for tool in TOOLS:
        assert tool.description and len(tool.description) > 40, tool.name
        assert tool.annotations and tool.annotations.read_only_hint is not None, tool.name
    changing = {t.name for t in TOOLS if not t.annotations.read_only_hint}
    assert {"timeline_edit", "render_start", "job_cancel"} <= changing
    assert {t.name for t in TOOLS if t.annotations.destructive_hint} == {"job_cancel"}
    assert {t.name for t in TOOLS if t.annotations.open_world_hint} == {"transcribe"}


def test_descriptions_stay_small() -> None:
    """All of this sits in the model's context for the whole session."""
    assert sum(len(t.model_dump_json(exclude_none=True)) for t in TOOLS) < 30_000


def test_no_tool_takes_commands_or_filters() -> None:
    names = {p for t in TOOLS for p in t.input_schema["properties"]}
    assert not {n for n in names if re.search(r"command|shell|args|filter|exec|(^|_)script", n)}


# Edits and fields that the guide mentions.
NOT_TOOLS = set("gain_db duck_db set_pacing set_gain mid_sentence lower_third blur_region "
                "fade_in fade_out sound_fade_in sound_fade_out "
                "set_dynamic_range show_captions adjust_clip split_clip".split())  # fmt: skip


def test_guide_names_only_real_tools() -> None:
    real = {t.name for t in TOOLS}
    code = set(re.findall(r"`([a-z]+_[a-z_]+)`", GUIDE)) - NOT_TOOLS
    assert code <= real, code - real


def test_tools_page_is_current() -> None:
    page = Path(__file__).parents[2] / "docs/TOOLS.md"
    assert page.read_text() == tools_page(), "run: python -m tests.docs"


def test_schemas_are_plain_json() -> None:
    for tool in TOOLS:
        json.dumps(tool.input_schema)
        assert tool.input_schema["type"] == "object"


def test_one_version_everywhere() -> None:
    """The store workflows read it from pyproject.toml."""
    root = Path(__file__).parents[2]
    project = re.search(r'^version = "(.+)"', (root / "pyproject.toml").read_text(), re.M)
    snap = re.search(r'^version: "(.+)"', (root / "snap/snapcraft.yaml").read_text(), re.M)
    assert project and snap and project[1] == snap[1] == __version__


def test_optional_fields_say_what_they_take_and_required_ones_may_be_null() -> None:
    edits = next(t for t in TOOLS if t.name == "timeline_edit").input_schema["$defs"]
    adjust = edits["AdjustClip"]["properties"]
    assert adjust["speed"]["type"] == "number" and adjust["speed"]["maximum"] == 20
    assert "null" not in json.dumps(adjust)
    hdr = edits["SetDynamicRange"]
    assert "hdr" in hdr["required"] and {"type": "null"} in hdr["properties"]["hdr"]["anyOf"]
