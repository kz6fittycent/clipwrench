# ClipWrench: notes for coding agents

A video editor for Linux that any AI drives over MCP. Strict snap. Layers: `core` <- `worker`, `mcp`, `cli`.

- How to build, test and the rules that must hold: `CONTRIBUTING.md`.
- Why things are the way they are: `docs/DECISIONS.md`. Add to it when you decide something.
- What the AI using ClipWrench is told: `src/clipwrench/mcp/guide.md`. Keep it true when tools change.
- Speech is never cut mid-sentence by default. Changing that is a product decision, not a tuning detail.
- An exit code is not proof. Check frames, pixels, sound and transcripts.
