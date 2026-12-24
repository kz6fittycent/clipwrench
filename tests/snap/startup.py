"""Time from launching the server command to its first protocol reply. Usage: startup.py <cmd...>"""

import json
import subprocess
import sys
import time

INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-11-25", "capabilities": {},
    "clientInfo": {"name": "timer", "version": "0"}}}  # fmt: skip

times = []
for _ in range(6):
    began = time.perf_counter()
    with subprocess.Popen(sys.argv[1:], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True) as proc:  # fmt: skip
        proc.stdin.write(json.dumps(INIT) + "\n")
        proc.stdin.flush()
        reply = json.loads(proc.stdout.readline())  # the first stdout line must be protocol
        times.append(time.perf_counter() - began)
        assert reply["id"] == 1
        proc.stdin.close()
print("first reply (s):", " ".join(f"{t:.2f}" for t in times))
