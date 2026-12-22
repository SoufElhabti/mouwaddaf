"""config.toml: defaults, validation, and no secrets on disk."""

from __future__ import annotations

from datetime import datetime, time

import pytest

from mouwaddaf.config import (
    Config,
    load_config,
    parse_config,
    parse_sim_start,
    render_config_template,
)
from mouwaddaf.errors import ConfigError


def test_empty_file_gives_the_defaults():
    cfg = parse_config("")
    assert cfg == Config()
    assert cfg.schedule.work_start == time(9, 0) and cfg.schedule.work_end == time(18, 0)
    assert cfg.schedule.workdays == (0, 1, 2, 3, 4)
    assert (cfg.schedule.session_minutes, cfg.schedule.min_gap_minutes) == (45, 30)
    assert (cfg.schedule.lunch_start, cfg.schedule.lunch_end) == (time(12, 30), time(13, 30))
    assert cfg.backend.name == "claude" and cfg.report.language == "en"
    assert cfg.report.notifiers == ("console", "file")
    assert cfg.time.time_scale == 1.0


def test_the_init_template_parses_to_the_defaults():
    assert parse_config(render_config_template()) == Config()


@pytest.mark.parametrize("backend", ["claude", "codex", "mock"])
@pytest.mark.parametrize("language", ["en", "fr", "darija"])
def test_the_template_carries_init_choices(backend, language):
    cfg = parse_config(render_config_template(backend, language, ("slack", "discord")))
    assert cfg.backend.name == backend
    assert cfg.report.language == language
    assert cfg.report.notifiers == ("slack", "discord")


def test_every_setting_can_be_changed():
    cfg = parse_config(
        """
        [schedule]
        work_start = "08:30"
        work_end = "17:00"
        workdays = ["sun", "mon", "tue", "wed", "thu"]
        session_minutes = 25
        min_gap_minutes = 5
        lunch_start = "12:00"
        lunch_end = "12:45"
        pacing = "asap"

        [backend]
        name = "command"
        max_attempts = 2
        [backend.command]
        template = "my-agent --prompt {prompt}"
        [backend.claude]
        model = "sonnet"
        allowed_tools = ["Read", "Edit"]
        [backend.codex]
        sandbox = "danger-full-access"
        [backend.mock]
        chunks = 5
        work_seconds = 1.5
        block_on = [2, 4]

        [report]
        notifiers = ["slack", "discord", "console", "file"]
        language = "darija"
        file = "progress.md"

        [time]
        time_scale = 540
        sim_start = "2026-01-05T08:50"
        """
    )
    assert cfg.schedule.work_start == time(8, 30) and cfg.schedule.pacing == "asap"
    assert cfg.schedule.workdays == (0, 1, 2, 3, 6)
    assert cfg.schedule.session_minutes == 25 and cfg.schedule.min_gap_minutes == 5
    assert cfg.backend.name == "command" and cfg.backend.max_attempts == 2
    assert cfg.backend.command.template == "my-agent --prompt {prompt}"
    assert cfg.backend.claude.model == "sonnet"
    assert cfg.backend.claude.allowed_tools == ("Read", "Edit")
    assert cfg.backend.codex.sandbox == "danger-full-access"
    assert cfg.backend.mock.chunks == 5 and cfg.backend.mock.block_on == (2, 4)
    assert cfg.report.notifiers == ("slack", "discord", "console", "file")
    assert cfg.report.language == "darija" and cfg.report.file == "progress.md"
    assert cfg.time.time_scale == 540.0 and cfg.time.sim_start == "2026-01-05T08:50"


def test_lunch_can_be_disabled():
    cfg = parse_config('[schedule]\nlunch_start = ""\nlunch_end = ""\n')
    assert not cfg.schedule.has_lunch


@pytest.mark.parametrize(
    "toml, message",
    [
        ("[schedule]\nwork_start = '18:00'\nwork_end = '09:00'", "earlier than work_end"),
        ("[schedule]\nwork_start = '9am'", "expected a time like"),
        ("[schedule]\nwork_start = '25:00'", "not a valid time"),
        ("[schedule]\nworkdays = ['funday']", "unknown day"),
        ("[schedule]\nworkdays = []", "at least one working day"),
        ("[schedule]\nsession_minutes = 0", "at least 1"),
        ("[schedule]\nsession_minutes = '45'", "expected int"),
        ("[schedule]\nmin_gap_minutes = -5", "cannot be negative"),
        ("[schedule]\nlunch_start = '13:30'\nlunch_end = '12:30'", "lunch_start must be earlier"),
        ("[schedule]\nlunch_start = '08:00'\nlunch_end = '09:30'", "inside working hours"),
        ("[schedule]\nsession_minutes = 300", "does not fit anywhere"),
        ("[schedule]\npacing = 'frantic'", "schedule.pacing"),
        ("[schedule]\nlunch = '12:00'", "unknown key"),
        ("[backend]\nname = 'gpt'", "backend.name must be one of"),
        ("[backend]\nname = 'command'", "template is empty"),
        ("[backend.command]\ntemplate = 'agent run'", "must contain {prompt}"),
        ("[backend]\nmax_attempts = 0", "at least 1"),
        ("[backend.mock]\nchunks = 2", "between 3 and 8"),
        ("[backend.mock]\nblock_on = ['two']", "list of chunk numbers"),
        ("[report]\nnotifiers = ['email']", "unknown notifier"),
        ("[report]\nlanguage = 'es'", "report.language"),
        ("[time]\ntime_scale = 0", "greater than 0"),
        ("[time]\nsim_start = 'monday morning'", "time.sim_start"),
        ("[webhooks]\nslack = 'x'", "unknown key"),
        ("this is not toml", "not valid TOML"),
    ],
)
def test_invalid_settings_are_rejected_with_a_clear_message(toml, message):
    with pytest.raises(ConfigError, match=message):
        parse_config(toml)


@pytest.mark.parametrize(
    "url",
    [
        "https://hooks.slack.com/services/T000/B000/XXXXXXXX",
        "https://discord.com/api/webhooks/1234/abcdef",
        "https://discordapp.com/api/webhooks/1234/abcdef",
    ],
)
def test_a_webhook_url_in_the_config_file_is_refused(url):
    with pytest.raises(ConfigError, match="environment"):
        parse_config(f'# {url}\n[report]\nlanguage = "en"\n')


def test_missing_config_file_points_to_init(tmp_path):
    with pytest.raises(ConfigError, match="mouwaddaf init"):
        load_config(tmp_path / "config.toml")


def test_sim_start_formats():
    today = datetime(2026, 3, 10, 15, 0)
    assert parse_sim_start("08:50", today) == datetime(2026, 3, 10, 8, 50)
    assert parse_sim_start("2026-01-05T08:50", today) == datetime(2026, 1, 5, 8, 50)
