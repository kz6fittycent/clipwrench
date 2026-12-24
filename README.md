# ClipWrench

**A video editor for Linux that your AI drives.** Put footage in a folder, connect an AI that speaks
[MCP](https://modelcontextprotocol.io), and say what you want. It looks at the pictures, reads what is said, cuts,
adds titles and music, renders, checks its own work, and hands you a finished file. You can stay in the terminal the
whole time.

> **Early days.** In the Snap Store for testing, in the `candidate` channel.

## What it does well

- **Renders outlive the chat.** Close the AI, or let it crash: the render carries on, and any new session can ask
  about it. If the render itself is interrupted, finished parts are reused.
- **It doesn't cut people off.** Speech is cut between whole sentences, in real silence. Pausing to think is fine.
- **It checks its own work.** After rendering it listens at every cut and looks at every title, and it measures loudness,
  black frames and music balance.
- **Shorts too.** *"Make three Shorts from my gas tank video."* Each is its own vertical edit of the same footage, with
  captions in the picture that light up word by word.
- **The whole job.** Titles, dissolves, zoom, color, stabilizing, blurs that follow a license plate, captions, chapters,
  thumbnails, vertical video, HDR, and export to Shotcut, Kdenlive or OpenTimelineIO.
- **Originals are never touched.** Results go in the project's `output` folder.
- **Private.** Speech recognition runs on your computer. No telemetry. Your AI service does see the stills and
  transcripts it asks for.
- **Confined.** A strict snap, and the AI can only reach media inside your project folders.

## Try it

You need a 64-bit PC (amd64) and Linux with `snapd`.

    sudo snap install clipwrench --candidate

Then run `clipwrench`. It shows you, step by step, where to put your footage and how to connect your AI, and after that
what the AI is doing. If something seems wrong, `clipwrench doctor` says what and how to fix it.

Then ask your AI: *"Edit the footage in my-video into a two minute video."*

The first time it listens to speech, it asks before downloading a 581 MB speech model.

More in the [wiki](https://github.com/kz6fittycent/clipwrench/wiki): setup, other AI apps, pacing, troubleshooting.

## How fast it cuts

    clipwrench pacing relaxed     # default: whole sentences, natural pauses kept
    clipwrench pacing brisk       # also cuts at pauses over 0.6 seconds
    clipwrench pacing tight       # cuts at every pause, for fast jump cuts

This sets the default for new projects. Add a project name to change just that one, or tell your AI "cut it faster".

## Help and contributing

[Open an issue](https://github.com/kz6fittycent/clipwrench/issues) for bugs and ideas. For developers:
[tools](docs/TOOLS.md), [design decisions](docs/DECISIONS.md), [security](SECURITY.md),
[building and testing](CONTRIBUTING.md).

License: GPL-3.0-or-later. Bundled programs and models keep their own licenses.
