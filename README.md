<img src="store/icon.png" width="96" align="right" alt="">

# ClipWrench

**A video editor for Linux that your AI drives.** Put footage in a folder, connect an AI that speaks
[MCP](https://modelcontextprotocol.io), and say what you want. It looks at the pictures, reads what is said, cuts,
adds titles and music, renders, checks its own work, and hands you a finished file. You can stay in the terminal the
whole time.

> **Early days.** In the Snap Store for testing, in the `candidate` channel.

![The ClipWrench screen: projects, a render at work, and what the AI is doing](store/screenshots/1-work.png)

## What it does well

- **Renders outlive the chat.** Close the AI, or let it crash: the render carries on, and any new session can ask
  about it. If the render itself is interrupted, finished parts are reused.
- **It doesn't cut people off.** Speech is cut between whole sentences, in real silence. Pausing to think is fine.
- **It checks its own work.** After rendering it listens at every cut and looks at every title, and it measures loudness,
  black frames and music balance.
- **Shorts too.** *"Make three Shorts from my gas tank video."* Each is its own vertical edit of the same footage, with
  captions in the picture that light up word by word.
- **The whole job.** Titles, dissolves, fades, zoom, color, stabilizing, blurs that follow a license plate, captions, chapters,
  eye-catching thumbnails, vertical video, HDR, and export to Shotcut, Kdenlive or OpenTimelineIO.
- **Ready to publish.** Ask for a publish kit: title, description with chapters, tags, captions and thumbnail in one
  folder. You upload it yourself; ClipWrench sends nothing.
- **Originals are never touched.** Results go in the project's `output` folder.
- **Private.** Speech recognition runs on your computer. No telemetry. Your AI service does see the stills and
  transcripts it asks for.
- **Confined.** A strict snap, and the AI can only reach media inside your project folders.

![A wide shot, and the vertical Short made from it, with captions](store/screenshots/3-short.png)

![An overview of an 11 minute video, as the AI sees it](store/screenshots/4-overview.png)

## Install

You need a 64-bit PC (amd64) and Linux with [`snapd`](https://snapcraft.io/docs/installing-snapd).

    sudo snap install clipwrench --candidate

An NVIDIA card makes rendering faster, but isn't needed. The first time your AI listens to speech, it asks before
downloading a 581 MB speech model.

## Connect your AI

ClipWrench has no AI of its own: you bring one. For Claude Code, this is all:

    claude mcp add --scope user clipwrench -- /snap/bin/clipwrench mcp

For the others, `clipwrench connect` shows what to do. Step by step, with how to check it:
[Connect your AI](https://github.com/kz6fittycent/clipwrench/wiki/Connect-your-AI).

| App | |
| --- | --- |
| Claude Code, Claude Desktop, OpenCode | tried by us |
| Codex, Gemini CLI, Cursor | instructions from their own documentation, not tried yet |
| Anything else that starts local MCP servers | should work |

![The Connect tab with the steps for Claude Code](store/screenshots/2-connect.png)

## Make a video

1. Put your footage in a folder of its own in `~/Videos/ClipWrench`, for example `~/Videos/ClipWrench/my-video`.
2. Ask your AI: *"Use clipwrench to edit the footage in my-video into a two minute video."*
3. The finished file is in `my-video/output`.

## Commands

| Command | What it does |
| --- | --- |
| `clipwrench` | The screen: how to connect, your projects, renders, and what your AI is doing |
| `clipwrench connect [app]` | How to connect your AI app |
| `clipwrench doctor` | Checks that everything works, and says how to fix what doesn't |
| `clipwrench jobs` | Recent renders and other jobs; `--cancel ID` stops one |
| `clipwrench render PROJECT` | Renders a project yourself; `--size` 4k, 1080p or vertical |
| `clipwrench pacing [relaxed, brisk or tight]` | How readily speech is cut. `relaxed`, the default, keeps whole sentences |
| `clipwrench serve` | For AI apps that need a web address |

`clipwrench --help` lists them, and `clipwrench COMMAND --help` explains one. More in the
[wiki](https://github.com/kz6fittycent/clipwrench/wiki/Commands).

![clipwrench --help, jobs and pacing in a terminal](store/screenshots/5-commands.png)

## Help and contributing

[Open an issue](https://github.com/kz6fittycent/clipwrench/issues) for bugs and ideas. For developers:
[tools](docs/TOOLS.md), [design decisions](docs/DECISIONS.md), [security](SECURITY.md),
[building and testing](CONTRIBUTING.md).

If ClipWrench is useful to you, you can support it on [Ko-fi](https://ko-fi.com/kz6fittycent) or
[Patreon](https://www.patreon.com/kz6fittycent).

License: GPL-3.0-or-later. Bundled programs and models keep their own licenses.
