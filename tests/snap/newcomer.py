"""A newcomer's first minutes with the installed snap: read the screen, do what it says.

Usage: python tests/snap/newcomer.py [app]
It needs pyte, and that AI app (default: opencode)
It must be a fresh install: snap remove --purge first.
The app gets throwaway settings, so your own are not touched.
"""

import fcntl
import json
import os
import pty
import re
import select
import struct
import subprocess
import sys
import tempfile
import termios
import time
from pathlib import Path

import pyte

APP = sys.argv[1] if len(sys.argv) > 1 else "opencode"

HELLO = (
    {"id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "hand-made", "version": "1"}}},
    {"method": "notifications/initialized"},
    {"id": 2, "method": "tools/call", "params": {"name": "project_list", "arguments": {}}},
)  # fmt: skip


class Terminal:
    """A real terminal as far as the program can tell, kept in memory."""

    def __init__(self, program: str) -> None:
        self.screen = pyte.Screen(110, 36)
        self.stream = pyte.ByteStream(self.screen)
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.environ["TERM"] = "xterm-256color"
            os.execv(program, [program])  # noqa: S606
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", 36, 110, 0, 0))

    def read(self, seconds: float) -> None:
        end = time.time() + seconds
        while time.time() < end:
            if select.select([self.fd], [], [], 0.1)[0]:
                try:
                    self.stream.feed(os.read(self.fd, 65536))
                except OSError:  # it quit
                    return

    def until(self, words: str, seconds: float = 20) -> str:
        end = time.time() + seconds
        while time.time() < end:
            self.read(0.2)
            shown = "\n".join(line.rstrip() for line in self.screen.display)
            if words in shown:
                return shown
        raise SystemExit(f"FAILED: {words!r} never appeared:\n{shown}")

    def press(self, key: str) -> None:
        os.write(self.fd, key.encode())


def main() -> None:
    began = time.time()
    terminal = Terminal("/snap/bin/clipwrench")
    try:
        first = terminal.until("Which AI app do you use?")
        print(f"screen after {time.time() - began:.1f} s\n{first}")
        assert "No AI has connected yet" in first

        # The screen's list has every app; the command prints the same text unwrapped.
        shown = subprocess.run(["/snap/bin/clipwrench", "connect", APP],
                               capture_output=True, text=True, check=True).stdout  # fmt: skip
        command = next(line for line in shown.splitlines() if " mcp add " in line)
        assert re.fullmatch(r"[\w /.-]+", command), command
        print(f"pasting: {command}")
        with tempfile.TemporaryDirectory(dir=Path.home()) as settings:
            env = {**os.environ, "XDG_CONFIG_HOME": settings}
            subprocess.run(command.split(), env=env, check=True, capture_output=True, timeout=30)
            live = subprocess.Popen([APP, "mcp", "list"], env=env, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, text=True)  # fmt: skip
            print(live.communicate(timeout=40)[0])
        after = terminal.until(APP)
        assert "No AI has connected yet" not in after

        # One that stays connected: the line turns, and the tool it uses shows up.
        with subprocess.Popen(["/snap/bin/clipwrench", "mcp"], stdin=subprocess.PIPE,
                              stdout=subprocess.DEVNULL, text=True) as server:  # fmt: skip
            for message in HELLO:
                server.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
                server.stdin.flush()
            terminal.until("Connected: hand-made")
            terminal.press("w")
            print(terminal.until("listed the projects"))
            server.stdin.close()
        terminal.until("No AI is connected right now")
        terminal.press("h")
        print(terminal.until("That was everything", 60))
        terminal.press("w")
        print(terminal.until("What your AI is doing"))
        terminal.press("q")
        terminal.read(2)
        for _ in range(50):
            gone, status = os.waitpid(terminal.pid, os.WNOHANG)
            if gone:
                break
            time.sleep(0.1)
        assert gone and status == 0, "q did not quit cleanly"
        print("OK")
    finally:
        os.close(terminal.fd)  # hangs up, which ends the program if it still runs


main()
