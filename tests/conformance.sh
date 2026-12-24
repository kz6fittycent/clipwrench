#!/bin/sh
# The official conformance suite against our real server. usage: tests/conformance.sh
# The suite can't send a token, so this serves the same app without one, on this machine only.
# Scenarios that need special test tools (such as test_simple_text) don't apply to a real product.
cd "$(dirname "$0")/.." || exit 1
port=18765
export SNAP_USER_COMMON="$(mktemp -d)" CLIPWRENCH_MEDIA="$(mktemp -d)"
.venv/bin/python -c "
import uvicorn
from clipwrench.mcp.server import http_app
uvicorn.run(http_app('127.0.0.1', $port, None), port=$port, log_level='error')" &
server=$!
trap 'kill $server' EXIT
sleep 2
failed=0
# These two checks call a diagnostic tool, test_missing_capability, that a real server doesn't have.
allowed="sep-2575-server-rejects-undeclared-capability sep-2575-missing-capability-http-400"
check() {
  out=$(mktemp -d)
  npx -y @modelcontextprotocol/conformance@0.2.0 server --url "http://127.0.0.1:$port/mcp" \
    --spec-version "$1" --scenario "$2" -o "$out" >/dev/null 2>&1
  find "$out" -name checks.json -exec cat {} + | python3 -c "
import json, sys
name, allowed = sys.argv[1], sys.argv[2].split()
checks = json.load(sys.stdin)
bad = [c for c in checks if c['status'] == 'FAILURE' and c['id'] not in allowed]
skipped = [c for c in checks if c['status'] == 'FAILURE' and c['id'] in allowed]
good = sum(c['status'] == 'SUCCESS' for c in checks)
note = f', {len(skipped)} need a test-only tool' if skipped else ''
print('FAIL' if bad or not good else 'pass', name, f'{good} checks passed{note}')
for c in bad: print('     ', c['id'], c.get('errorMessage'))
sys.exit(bool(bad) or not good)" "$1 $2" "$allowed" || failed=1
}
for s in server-initialize ping tools-list prompts-list dns-rebinding-protection; do
  check 2025-11-25 $s
done
for s in server-stateless tools-list prompts-list dns-rebinding-protection caching http-header-validation; do
  check 2026-07-28 $s
done 2>/dev/null
exit $failed
