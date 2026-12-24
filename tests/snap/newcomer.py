"""A newcomer's first minutes with the installed snap: read the screen, do what it says, nothing else.

Usage: python tests/snap/newcomer.py [app]     needs tmux, and that AI app (default: opencode)
The app gets throwaway settings, so your own are not touched.
"""

import os
import re
import subprocess
import sys
import tempfile
import time

APP = sys.argv[1] if len(sys.argv) > 1 else "opencode"
NAME = "clipwrench-newcomer"


def tmux(*args: str) -> str:
    return subprocess.run(["tmux", "-L", NAME, *args], capture_output=True, text=True).stdout


def screen(words: str, seconds: float = 20) -> str:
    end = time.time() + seconds
    while time.time() < end:
        shown = tmux("capture-pane", "-p", "-t", NAME)
        if words in shown:
            return shown
        time.sleep(0.2)
    raise SystemExit(f"FAILED: {words!r} never appeared:\n{shown}")


def main() -> None:
    began = time.time()
    tmux("new-session", "-d", "-s", NAME, "-x", "110", "-y", "36", "/snap/bin/clipwrench")
    try:
        first = screen("Which AI app do you use?")
        print(f"screen after {time.time() - began:.1f} s\n{first}")
        assert "No AI has connected yet" in first

        # The screen's list has every app; the command prints the same text unwrapped.
        shown = subprocess.run(["/snap/bin/clipwrench", "connect", APP],
                               capture_output=True, text=True, check=True).stdout  # fmt: skip
        command = next(line for line in shown.splitlines() if " mcp add " in line)
        assert re.fullmatch(r"[\w /.-]+", command), command
        print(f"pasting: {command}")
        with tempfile.TemporaryDirectory(dir=os.path.expanduser("~")) as settings:
            env = {**os.environ, "XDG_CONFIG_HOME": settings}
            subprocess.run(command.split(), env=env, check=True, capture_output=True, timeout=30)
            live = subprocess.Popen([APP, "mcp", "list"], env=env, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, text=True)  # fmt: skip
            print(live.communicate(timeout=40)[0])
        time.sleep(1.5)
        after = screen(APP)
        assert "No AI has connected yet" not in after
        tmux("send-keys", "-t", NAME, "h")
        print(screen("That was everything", 60))
        tmux("send-keys", "-t", NAME, "w")
        print(screen("What your AI is doing"))
        tmux("send-keys", "-t", NAME, "q")
        time.sleep(1.5)
        assert NAME not in tmux("ls"), "q did not quit"
        print("OK")
    finally:
        tmux("kill-server")


main()
