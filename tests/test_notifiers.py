"""Each notifier's payload, and where webhook URLs may (not) come from."""

from __future__ import annotations

import io
import json

import pytest

from mouwaddaf.clock import FakeClock
from mouwaddaf.config import DISCORD_ENV, SLACK_ENV, ReportConfig
from mouwaddaf.notifiers import (
    ConsoleNotifier,
    DiscordNotifier,
    FileNotifier,
    SlackNotifier,
    build_notifiers,
    discord_payloads,
    discord_text,
    redact,
    send_report,
    slack_payload,
    split_message,
)
from mouwaddaf.notifiers.base import Notifier

from .conftest import MONDAY_0850
from .helpers import COMMIT, sample_report

# ---- Slack


def test_slack_payload_shape():
    report = sample_report()
    payload = slack_payload(report)
    assert set(payload) == {"text", "blocks"}
    assert payload["text"] == report.render_text()  # notification fallback
    kinds = [block["type"] for block in payload["blocks"]]
    assert kinds == ["header", "context", "section", "section", "divider", "section"]
    header = payload["blocks"][0]["text"]
    assert header["type"] == "plain_text" and "Session report" in header["text"]
    json.dumps(payload)  # must be serialisable


def test_slack_payload_has_the_three_parts_in_order():
    payload = slack_payload(sample_report())
    done, upcoming, manager = (
        payload["blocks"][2]["text"]["text"],
        payload["blocks"][3]["text"]["text"],
        payload["blocks"][5]["text"]["text"],
    )
    assert done.startswith("*(a) What was done this session*")
    assert f"`{COMMIT[:7]}`" in done and "`app/login.py`" in done
    assert upcoming.startswith("*(b) What's next*")
    assert manager.startswith("*(c) For your N+1*")
    assert "The sign-in screen now exists." in manager


def test_slack_escapes_mrkdwn_control_characters():
    payload = slack_payload(sample_report(summary="Compared a < b && c > d for <!channel>."))
    done = payload["blocks"][2]["text"]["text"]
    assert "a &lt; b &amp;&amp; c &gt; d" in done
    assert "<!channel>" not in done


def test_slack_sections_stay_under_the_block_limit():
    payload = slack_payload(sample_report(summary="word " * 2000))
    for block in payload["blocks"]:
        if block["type"] == "section":
            assert len(block["text"]["text"]) <= 3000
    assert len(payload["blocks"][0]["text"]["text"]) <= 150


def test_slack_posts_json_to_the_webhook(webhooks):
    delivery = SlackNotifier(webhooks.env(), FakeClock(MONDAY_0850)).send(sample_report())
    assert delivery.ok and delivery.notifier == "slack"
    [request] = webhooks.requests
    assert request["path"].startswith("/slack/")
    assert request["content_type"].startswith("application/json")
    assert request["json"] == slack_payload(sample_report())


# ---- Discord


def test_discord_short_report_is_one_message():
    payloads = discord_payloads(sample_report())
    assert len(payloads) == 1
    [payload] = payloads
    assert payload["username"] == "mouwaddaf"
    assert payload["allowed_mentions"] == {"parse": []}  # agent text can never ping people
    content = payload["content"]
    assert content.index("**(a) What was done this session**") < content.index(
        "**(b) What's next**"
    ) < content.index("**(c) For your N+1**")
    assert f"`{COMMIT[:7]}`" in content


def test_discord_splits_messages_over_2000_characters():
    long_summary = " ".join(f"Sentence number {n} of the summary." for n in range(200))
    report = sample_report(summary=long_summary)
    full = discord_text(report)
    assert len(full) > 2000
    payloads = discord_payloads(report)
    assert len(payloads) > 1
    assert all(len(payload["content"]) <= 2000 for payload in payloads)
    rebuilt = " ".join(payload["content"] for payload in payloads)
    assert rebuilt.split() == full.split(), "splitting must not lose or reorder text"
    assert "(a)" in payloads[0]["content"] and "(c)" in payloads[-1]["content"]


def test_split_message_prefers_line_boundaries():
    text = "\n".join(f"line {n:03d} " + "x" * 40 for n in range(100))
    pieces = split_message(text, limit=500)
    assert all(len(piece) <= 500 for piece in pieces)
    assert "\n".join(pieces) == text
    assert all(piece.startswith("line ") for piece in pieces)


def test_split_message_hard_splits_a_word_longer_than_the_limit():
    pieces = split_message("y" * 4500, limit=2000)
    assert [len(piece) for piece in pieces] == [2000, 2000, 500]


def test_split_message_edge_cases():
    assert split_message("short") == ["short"]
    assert split_message("") == []
    assert split_message("x" * 2000) == ["x" * 2000]
    assert [len(p) for p in split_message("x" * 2001)] == [2000, 1]
    with pytest.raises(ValueError):
        split_message("text", limit=0)


def test_discord_posts_every_piece_in_order(webhooks):
    long_summary = " ".join(f"Sentence number {n} of the summary." for n in range(200))
    report = sample_report(summary=long_summary)
    delivery = DiscordNotifier(webhooks.env(), FakeClock(MONDAY_0850)).send(report)
    assert delivery.ok
    received = [request["json"] for request in webhooks.for_path("/discord/")]
    assert received == discord_payloads(report)
    assert delivery.detail == f"{len(received)} message(s)"


def test_rate_limited_webhook_is_retried(webhooks):
    webhooks.fail_next = [429]
    delivery = DiscordNotifier(webhooks.env(), FakeClock(MONDAY_0850)).send(sample_report())
    assert delivery.ok and len(webhooks.requests) == 1


# ---- console and file


def test_console_prints_the_plain_report():
    stream = io.StringIO()
    report = sample_report()
    delivery = ConsoleNotifier(stream).send(report)
    assert delivery.ok
    assert report.render_text() in stream.getvalue()


def test_file_notifier_appends_markdown(tmp_path):
    path = tmp_path / "out" / "reports.md"
    notifier = FileNotifier(path)
    first = sample_report()
    second = sample_report(session=2, summary="Second session summary.")
    assert notifier.send(first).ok and notifier.send(second).ok
    text = path.read_text(encoding="utf-8")
    assert text.count("## mouwaddaf · Session report") == 2
    assert text.index("Added the login form") < text.index("Second session summary.")
    for heading in ("### (a) What was done", "### (b) What's next", "### (c) For your N+1"):
        assert text.count(heading) == 2


def test_file_notifier_reports_failure_instead_of_raising(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("not a directory")
    delivery = FileNotifier(blocker / "reports.md").send(sample_report())
    assert not delivery.ok


# ---- webhook URLs: environment only, never on disk or in logs


def test_missing_env_var_is_a_failed_delivery_not_a_crash():
    delivery = SlackNotifier({}, FakeClock(MONDAY_0850)).send(sample_report())
    assert not delivery.ok and SLACK_ENV in delivery.detail
    delivery = DiscordNotifier({}, FakeClock(MONDAY_0850)).send(sample_report())
    assert not delivery.ok and DISCORD_ENV in delivery.detail


def test_non_http_urls_are_refused():
    env = {SLACK_ENV: "file:///etc/passwd"}
    delivery = SlackNotifier(env, FakeClock(MONDAY_0850)).send(sample_report())
    assert not delivery.ok and "http(s)" in delivery.detail


def test_failure_details_never_contain_the_url():
    secret = "http://127.0.0.1:9/slack/T000/B000/slack-secret-token-xyz"  # nothing listens here
    env = {SLACK_ENV: secret, DISCORD_ENV: secret.replace("slack", "discord")}
    for notifier in (SlackNotifier(env, FakeClock(MONDAY_0850)), DiscordNotifier(env, FakeClock(MONDAY_0850))):
        delivery = notifier.send(sample_report())
        assert not delivery.ok
        assert "secret-token" not in delivery.detail and "127.0.0.1" not in delivery.detail


def test_http_errors_are_reported_without_the_url(webhooks):
    webhooks.fail_next = [404]
    delivery = SlackNotifier(webhooks.env(), FakeClock(MONDAY_0850)).send(sample_report())
    assert not delivery.ok and delivery.detail == "HTTP 404"


def test_redact_removes_urls_and_their_secret_path():
    env = {SLACK_ENV: "https://hooks.slack.com/services/T0/B0/abcdefSECRET"}
    text = "POST https://hooks.slack.com/services/T0/B0/abcdefSECRET failed; path services/T0/B0/abcdefSECRET"
    cleaned = redact(text, env)
    assert "SECRET" not in cleaned and cleaned.count("[redacted]") == 2
    assert redact("nothing secret", {}) == "nothing secret"


def test_send_report_survives_a_broken_notifier_and_redacts():
    class Exploding(Notifier):
        name = "boom"

        def send(self, report):
            raise RuntimeError("https://hooks.slack.com/services/T0/B0/abcdefSECRET")

    env = {SLACK_ENV: "https://hooks.slack.com/services/T0/B0/abcdefSECRET"}
    stream = io.StringIO()
    deliveries = send_report(sample_report(), [Exploding(), ConsoleNotifier(stream)], env)
    assert [d.ok for d in deliveries] == [False, True]
    assert "SECRET" not in deliveries[0].detail
    assert stream.getvalue()  # the console notifier still ran


def test_build_notifiers_follows_the_config_order(tmp_path):
    cfg = ReportConfig(notifiers=("slack", "discord", "console", "file"), file="r.md")
    notifiers = build_notifiers(cfg, tmp_path, {}, FakeClock(MONDAY_0850))
    assert [n.name for n in notifiers] == ["slack", "discord", "console", "file"]
    assert notifiers[3].path == tmp_path / "r.md"
