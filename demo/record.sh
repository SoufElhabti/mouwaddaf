#!/usr/bin/env bash
# Re-record demo/demo.gif from demo/demo.sh.
#
# Needs asciinema (https://asciinema.org) and agg (https://github.com/asciinema/agg).
# Writes demo/demo.cast (the terminal recording) and demo/demo.gif.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AGG="${AGG:-agg}"

command -v asciinema >/dev/null || { echo "record: asciinema is not installed" >&2; exit 1; }
command -v "$AGG" >/dev/null || { echo "record: agg is not installed (or set AGG=/path/to/agg)" >&2; exit 1; }

asciinema rec --overwrite --quiet --cols 100 --rows 34 \
  --command "bash '$HERE/demo.sh'" "$HERE/demo.cast"

"$AGG" --font-family "JetBrains Mono,DejaVu Sans Mono,Liberation Mono" --font-size 14 \
  --theme monokai --idle-time-limit 8 --last-frame-duration 8 \
  "$HERE/demo.cast" "$HERE/demo.gif"

echo "recorded: $HERE/demo.cast"
echo "rendered: $HERE/demo.gif"
