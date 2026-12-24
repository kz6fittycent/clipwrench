# Building and testing

You need [uv](https://docs.astral.sh/uv/), ffmpeg, espeak-ng, and the DejaVu and
Noto fonts (`fonts-dejavu-core fonts-noto-core fonts-noto-color-emoji fonts-noto-cjk`). Node is needed for conformance tests.

    uv sync
    uv run ruff format src tests && uv run ruff check src tests && uv run mypy && uv run lint-imports
    uv run pytest -n auto --dist worksteal
    uv run python -m tests.docs      # after changing a tool: rewrites docs/TOOLS.md
    tests/conformance.sh             # official MCP conformance suite

Set `CLIPWRENCH_TEST_MODELS` to a folder with the speech models (as in `~/snap/clipwrench/common/models`) to include
the speech tests. `tests/quality/cuts.py` measures how clean cuts are on a recording of your own.

## Rules

- `core` imports nothing from `mcp`, `cli` or `worker`. Only `mcp/sdk.py` imports the MCP SDK.
- Positions are whole frames, never seconds.
- Text reaches ffmpeg only through files. No `shell=True`, `eval` or `pickle`.
- Heavy imports stay inside the functions that use them, so the server starts fast.
- In stdio mode, stdout belongs to the protocol.
- A test checks the result itself (frames, pixels, sound), not only an exit code. Test media is generated, never real
  footage.
- US spelling.
