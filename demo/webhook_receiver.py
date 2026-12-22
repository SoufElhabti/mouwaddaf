#!/usr/bin/env python3
"""A local stand-in for Slack and Discord incoming webhooks.

It accepts the POSTs mouwaddaf sends and prints each incoming report, so you
can see exactly what would land in your channel without a real webhook:

    python3 demo/webhook_receiver.py --port 8765
    export MOUWADDAF_SLACK_WEBHOOK=http://127.0.0.1:8765/slack/demo
    export MOUWADDAF_DISCORD_WEBHOOK=http://127.0.0.1:8765/discord/demo

Slack payloads are read from their ``text`` field, Discord payloads from
``content``. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import sys
import textwrap
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

COLORS = {"slack": "\033[35m", "discord": "\033[34m"}
BOLD, DIM, RESET = "\033[1m", "\033[2m", "\033[0m"


def channel_of(path: str) -> str:
    first = path.strip("/").split("/", 1)[0].lower()
    return first if first in COLORS else "webhook"


def body_text(channel: str, payload: dict) -> str:
    if channel == "discord":
        return str(payload.get("content", ""))
    return str(payload.get("text", payload.get("content", "")))


def manager_section(text: str) -> str:
    """Everything from the "(c)" heading on: the forward-ready paragraph."""
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if line.lstrip("*# ").startswith("(c) "):
            return "\n".join(lines[index:])
    return text


def render(channel: str, text: str, compact: bool, width: int, color: bool) -> str:
    tint = COLORS.get(channel, "") if color else ""
    bold, dim, reset = (BOLD, DIM, RESET) if color else ("", "", "")
    shown = manager_section(text) if compact else text
    note = " (showing the N+1 part only)" if compact else ""
    label = f" incoming {channel} webhook{note} "
    out = [f"{tint}┌─{bold}{label}{reset}{tint}{'─' * max(2, width - len(label) - 2)}{reset}"]
    for line in shown.splitlines():
        wrapped = textwrap.wrap(line, width - 4, subsequent_indent="  ") or [""]
        for piece in wrapped:
            out.append(f"{tint}│{reset} {piece}")
    out.append(f"{tint}└{'─' * (width - 1)}{reset}")
    return "\n".join(out)


def make_handler(compact: set[str], width: int, color: bool):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 (http.server naming)
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8", errors="replace")
            channel = channel_of(self.path)
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                self.send_response(400)
                self.end_headers()
                return
            text = body_text(channel, payload if isinstance(payload, dict) else {})
            sys.stdout.write(render(channel, text, channel in compact, width, color) + "\n")
            sys.stdout.flush()
            if channel == "discord":  # Discord answers 204 No Content
                self.send_response(204)
                self.end_headers()
            else:  # Slack answers 200 "ok"
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                self.wfile.write(b"ok")

        def log_message(self, *args):  # keep the terminal for the reports
            pass

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=0, help="port to listen on (0: any free port)")
    parser.add_argument("--port-file", help="write the chosen port to this file")
    parser.add_argument(
        "--compact",
        action="append",
        default=[],
        metavar="CHANNEL",
        help='print only the "For your N+1" part for this channel (slack or discord)',
    )
    parser.add_argument("--width", type=int, default=96)
    parser.add_argument("--no-color", action="store_true")
    args = parser.parse_args()

    handler = make_handler(set(args.compact), args.width, not args.no_color)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), handler)
    port = server.server_address[1]
    if args.port_file:
        with open(args.port_file, "w", encoding="utf-8") as handle:
            handle.write(str(port))
    else:
        print(f"listening on http://127.0.0.1:{port}  (POST to /slack/... or /discord/...)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
