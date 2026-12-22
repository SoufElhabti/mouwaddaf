#!/usr/bin/env bash
# mouwaddaf demo: a whole workday in about a minute.
#
# A fresh temporary git repository, the offline mock agent, a simulated clock
# (time_scale = 540, so 09:00-18:00 takes 60 seconds) and a local webhook
# receiver that prints every report "Slack" and "Discord" receive.
#
# Needs only git and Python 3.11+. Nothing is installed, nothing leaves your
# machine, and everything it creates is deleted at the end.
#
#   bash demo/demo.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(dirname "$HERE")"
PYTHON="${PYTHON:-python3}"
TASK="Add a /health endpoint with tests"
BRANCH="mouwaddaf/add-a-health-endpoint-with-tests"

if ! "$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
  echo "demo: Python 3.11 or newer is required (set PYTHON=/path/to/python3)" >&2
  exit 1
fi
command -v git >/dev/null || { echo "demo: git is required" >&2; exit 1; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/mouwaddaf-demo.XXXXXX")"
RECEIVER_PID=""
RUN_PID=""
cleanup() {
  [ -n "$RUN_PID" ] && kill "$RUN_PID" 2>/dev/null || true
  [ -n "$RECEIVER_PID" ] && kill "$RECEIVER_PID" 2>/dev/null || true
  rm -rf "$WORK"
}
trap cleanup EXIT

# `mouwaddaf` on PATH runs this checkout, whether or not it is installed.
mkdir -p "$WORK/bin"
cat > "$WORK/bin/mouwaddaf" <<SHIM
#!/bin/sh
PYTHONPATH="$ROOT/src\${PYTHONPATH:+:\$PYTHONPATH}" exec "$PYTHON" -m mouwaddaf "\$@"
SHIM
chmod +x "$WORK/bin/mouwaddaf"
export PATH="$WORK/bin:$PATH"
export NO_PROXY="127.0.0.1,localhost" no_proxy="127.0.0.1,localhost"

bold() { printf '\033[1m%s\033[0m\n' "$*"; }
note() { printf '\033[2m# %s\033[0m\n' "$*"; }
# run "<command as typed>": print it like a prompt line, then execute it.
run() { printf '\n'; bold "\$ $1"; eval "$1"; }

# ---- a local stand-in for Slack and Discord
"$PYTHON" "$HERE/webhook_receiver.py" --port-file "$WORK/port" --compact discord &
RECEIVER_PID=$!
for _ in $(seq 1 100); do [ -s "$WORK/port" ] && break; sleep 0.05; done
[ -s "$WORK/port" ] || { echo "demo: the webhook receiver did not start" >&2; exit 1; }
PORT="$(cat "$WORK/port")"
export MOUWADDAF_SLACK_WEBHOOK="http://127.0.0.1:$PORT/slack/demo"
export MOUWADDAF_DISCORD_WEBHOOK="http://127.0.0.1:$PORT/discord/demo"

# ---- a fresh repository
mkdir "$WORK/shop-api"
cd "$WORK/shop-api"
git init -q -b main
git config user.name "Demo Developer"
git config user.email "dev@example.test"
git config commit.gpgsign false
printf '# shop-api\n' > README.md
git add README.md
git commit -q -m "initial commit"

bold "mouwaddaf demo: one workday (09:00-18:00) in about 60 seconds"
note "fresh repo, offline mock agent, reports go to a local Slack/Discord stand-in"

run 'mouwaddaf init --backend mock --notifiers slack,discord'

# Demo settings: simulated clock, and the mock agent asks a question on chunk 2.
"$PYTHON" - <<'PY'
from pathlib import Path

config = Path(".mouwaddaf/config.toml")
text = config.read_text(encoding="utf-8")
for old, new in {
    "time_scale = 1.0": "time_scale = 540.0",
    'sim_start = ""': 'sim_start = "2026-01-05T08:50"',
    "work_seconds = 0.0": "work_seconds = 0.6",
    "block_on = []": "block_on = [2]",
}.items():
    assert old in text, old
    text = text.replace(old, new)
config.write_text(text, encoding="utf-8")
PY
note "config.toml: time_scale = 540 (Monday 08:50 is now), mock agent asks a question on chunk 2"

run "mouwaddaf start \"$TASK\""

printf '\n'; bold "\$ mouwaddaf run &"
mouwaddaf run &
RUN_PID=$!

state() {
  mouwaddaf status --json | "$PYTHON" -c 'import json, sys; print(json.load(sys.stdin)["state"])'
}

# Mid-morning, between two sessions: what is the agent doing?
sleep 9
run 'mouwaddaf status'

# In the afternoon the agent gets stuck and asks. Answer it.
for _ in $(seq 1 400); do [ "$(state)" = "blocked" ] && break; sleep 0.25; done
[ "$(state)" = "blocked" ] || { echo "demo: the agent never asked its question" >&2; exit 1; }
sleep 2
run 'mouwaddaf answer "Keep the current behaviour for existing users."'

wait "$RUN_PID"
RUN_PID=""

# A clean run delivered every report to both stand-in webhooks.
if grep -q '"ok":false' .mouwaddaf/journal.jsonl; then
  echo "demo: a report could not be delivered to the local webhook receiver" >&2
  exit 1
fi

sleep 1
run "git log --oneline $BRANCH"
run 'git status --short --branch'
sleep 1
run 'mouwaddaf inspect'
printf '\n'
