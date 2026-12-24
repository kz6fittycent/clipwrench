# Security

Report problems privately through **Security > Report a vulnerability** on GitHub, not in a public issue.

## What ClipWrench assumes

The AI may be wrong or misled, and text in media (speech, file names, metadata) may be hostile.

- No tool runs shell commands or accepts raw ffmpeg arguments.
- Media paths are resolved, links included, and must stay inside the project folder.
- Text reaches ffmpeg through files, never as filter syntax.
- Tool output taken from media is labelled as content, not instructions. This lowers the risk of prompt injection; it
  can't remove it.
- Originals are never written to. Generated files go in `output/` and `.work/`.
- The snap is strictly confined. It can read your home folder except hidden files, but the tools only open projects.
- The server keeps a local list of which AI app used which tool in which project, for the terminal screen. It holds no
  transcripts or pictures and never leaves the computer.
- No telemetry. The network is used only to download speech models, after a yes, and for `clipwrench serve`.

## HTTP mode

`clipwrench serve` listens on this computer only, needs a token, and checks the Host and Origin headers. `--lan` lets
other computers in. That traffic is **not encrypted**: use it only on a network you trust. Never put it on the internet.
