"""The job list, opened by several programs at once."""

import shutil
import subprocess
import sys
import time
from pathlib import Path

OPEN = """
import sys, time
from clipwrench.core.jobs import database
while time.time() < float(sys.argv[1]):
    pass
with database() as con:
    con.execute("SELECT count(*) FROM jobs").fetchone()
"""


def test_many_can_be_the_first_to_open_it(home: Path) -> None:
    for _ in range(6):
        shutil.rmtree(home / "common", ignore_errors=True)
        start = str(time.time() + 0.7)
        command = [sys.executable, "-c", OPEN, start]
        all_at_once = [subprocess.Popen(command, stderr=subprocess.PIPE) for _ in range(8)]
        problems = [p.communicate()[1].decode()[-300:] for p in all_at_once]
        assert not any(problems), problems
