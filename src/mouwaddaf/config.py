"""Configuration: ``.mouwaddaf/config.toml``.

Read with the standard library ``tomllib``. There is no TOML writer in the
standard library, so ``init`` writes the commented template below.

Secrets never live here: webhook URLs come from environment variables only,
and a config file that contains one is rejected.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from datetime import datetime, time
from pathlib import Path

from .errors import ConfigError

DIR_NAME = ".mouwaddaf"
CONFIG_FILE = "config.toml"
TASK_FILE = "task.md"
PLAN_FILE = "plan.json"
JOURNAL_FILE = "journal.jsonl"
STATE_FILE = "state.json"
LOCK_FILE = "lock"
WORKTREE_DIR = "worktree"
HOOKS_DIR = "hooks"

BRANCH_PREFIX = "mouwaddaf/"

BACKENDS = ("claude", "codex", "command", "mock")
NOTIFIERS = ("slack", "discord", "console", "file")
LANGUAGES = ("en", "fr", "darija")
PACINGS = ("spread", "asap")
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

SLACK_ENV = "MOUWADDAF_SLACK_WEBHOOK"
DISCORD_ENV = "MOUWADDAF_DISCORD_WEBHOOK"

_SECRET_PATTERNS = (
    re.compile(r"hooks\.slack\.com/", re.I),
    re.compile(r"discord(app)?\.com/api/webhooks/", re.I),
)


@dataclass(frozen=True)
class ScheduleConfig:
    work_start: time = time(9, 0)
    work_end: time = time(18, 0)
    workdays: tuple[int, ...] = (0, 1, 2, 3, 4)  # Monday = 0
    session_minutes: int = 45
    min_gap_minutes: int = 30
    lunch_start: time | None = time(12, 30)
    lunch_end: time | None = time(13, 30)
    pacing: str = "spread"

    @property
    def has_lunch(self) -> bool:
        return (
            self.lunch_start is not None
            and self.lunch_end is not None
            and self.lunch_start < self.lunch_end
        )


@dataclass(frozen=True)
class ClaudeConfig:
    bin: str = "claude"
    model: str = ""
    permission_mode: str = "acceptEdits"
    allowed_tools: tuple[str, ...] = ("Read", "Edit", "Write", "Glob", "Grep", "Bash")
    extra_args: tuple[str, ...] = ()


@dataclass(frozen=True)
class CodexConfig:
    bin: str = "codex"
    model: str = ""
    sandbox: str = "workspace-write"
    extra_args: tuple[str, ...] = ()


@dataclass(frozen=True)
class CommandConfig:
    template: str = ""
    plan_template: str = ""


@dataclass(frozen=True)
class MockConfig:
    chunks: int = 3
    work_seconds: float = 0.0
    block_on: tuple[int, ...] = ()


@dataclass(frozen=True)
class BackendConfig:
    name: str = "claude"
    max_attempts: int = 3
    claude: ClaudeConfig = field(default_factory=ClaudeConfig)
    codex: CodexConfig = field(default_factory=CodexConfig)
    command: CommandConfig = field(default_factory=CommandConfig)
    mock: MockConfig = field(default_factory=MockConfig)


@dataclass(frozen=True)
class ReportConfig:
    notifiers: tuple[str, ...] = ("console", "file")
    language: str = "en"
    file: str = "reports.md"


@dataclass(frozen=True)
class TimeConfig:
    time_scale: float = 1.0
    sim_start: str = ""


@dataclass(frozen=True)
class Config:
    schedule: ScheduleConfig = field(default_factory=ScheduleConfig)
    backend: BackendConfig = field(default_factory=BackendConfig)
    report: ReportConfig = field(default_factory=ReportConfig)
    time: TimeConfig = field(default_factory=TimeConfig)


# --------------------------------------------------------------------------
# parsing helpers


def parse_hhmm(value: object, key: str) -> time:
    if not isinstance(value, str) or not re.fullmatch(r"\d{1,2}:\d{2}", value.strip()):
        raise ConfigError(f"{key}: expected a time like \"09:00\", got {value!r}")
    hours, minutes = (int(part) for part in value.strip().split(":"))
    if hours > 23 or minutes > 59:
        raise ConfigError(f"{key}: {value!r} is not a valid time of day")
    return time(hours, minutes)


def parse_sim_start(value: str, today: datetime) -> datetime:
    """``"08:50"`` (today) or a full ISO datetime such as ``"2026-01-05T08:50"``."""
    value = value.strip()
    if re.fullmatch(r"\d{1,2}:\d{2}", value):
        return datetime.combine(today.date(), parse_hhmm(value, "time.sim_start"))
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ConfigError(
            f"time.sim_start: expected \"HH:MM\" or an ISO datetime, got {value!r}"
        ) from exc
    return parsed.replace(tzinfo=None)


def _table(data: dict, key: str) -> dict:
    value = data.get(key, {})
    if not isinstance(value, dict):
        raise ConfigError(f"[{key}] must be a table")
    return value


def _check_keys(table: dict, allowed: set[str], where: str) -> None:
    unknown = sorted(set(table) - allowed)
    if unknown:
        raise ConfigError(
            f"[{where}] unknown key(s): {', '.join(unknown)}. "
            f"Allowed: {', '.join(sorted(allowed))}"
        )


def _typed(table: dict, key: str, kind: type | tuple[type, ...], default, where: str):
    if key not in table:
        return default
    value = table[key]
    if isinstance(value, bool) or not isinstance(value, kind):
        expected = kind.__name__ if isinstance(kind, type) else "number"
        raise ConfigError(f"{where}.{key}: expected {expected}, got {value!r}")
    return value


def _str_list(table: dict, key: str, default: tuple[str, ...], where: str) -> tuple[str, ...]:
    if key not in table:
        return default
    value = table[key]
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigError(f"{where}.{key}: expected a list of strings, got {value!r}")
    return tuple(value)


def _minutes(t: time) -> int:
    return t.hour * 60 + t.minute


# --------------------------------------------------------------------------
# loading


def parse_config(text: str) -> Config:
    for pattern in _SECRET_PATTERNS:
        if pattern.search(text):
            raise ConfigError(
                "config.toml contains a webhook URL. Webhook URLs must only be "
                f"provided through the {SLACK_ENV} and {DISCORD_ENV} environment "
                "variables; remove it from the file."
            )
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"config.toml is not valid TOML: {exc}") from exc
    _check_keys(data, {"schedule", "backend", "report", "time"}, "config")

    return Config(
        schedule=_parse_schedule(_table(data, "schedule")),
        backend=_parse_backend(_table(data, "backend")),
        report=_parse_report(_table(data, "report")),
        time=_parse_time(_table(data, "time")),
    )


def load_config(path: Path) -> Config:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ConfigError(f"{path} not found. Run `mouwaddaf init` first.") from exc
    return parse_config(text)


def _parse_schedule(table: dict) -> ScheduleConfig:
    where = "schedule"
    _check_keys(
        table,
        {
            "work_start",
            "work_end",
            "workdays",
            "session_minutes",
            "min_gap_minutes",
            "lunch_start",
            "lunch_end",
            "pacing",
        },
        where,
    )
    defaults = ScheduleConfig()
    work_start = (
        parse_hhmm(table["work_start"], "schedule.work_start")
        if "work_start" in table
        else defaults.work_start
    )
    work_end = (
        parse_hhmm(table["work_end"], "schedule.work_end")
        if "work_end" in table
        else defaults.work_end
    )
    if work_start >= work_end:
        raise ConfigError("schedule: work_start must be earlier than work_end")

    days = _str_list(table, "workdays", tuple(WEEKDAYS[d] for d in defaults.workdays), where)
    workdays = []
    for day in days:
        key = day.strip().lower()[:3]
        if key not in WEEKDAYS:
            raise ConfigError(f"schedule.workdays: unknown day {day!r} (use mon..sun)")
        workdays.append(WEEKDAYS.index(key))
    if not workdays:
        raise ConfigError("schedule.workdays: at least one working day is required")

    session = _typed(table, "session_minutes", int, defaults.session_minutes, where)
    gap = _typed(table, "min_gap_minutes", int, defaults.min_gap_minutes, where)
    if session < 1:
        raise ConfigError("schedule.session_minutes must be at least 1")
    if gap < 0:
        raise ConfigError("schedule.min_gap_minutes cannot be negative")

    lunch_start: time | None = defaults.lunch_start
    lunch_end: time | None = defaults.lunch_end
    if "lunch_start" in table or "lunch_end" in table:
        raw_start = table.get("lunch_start", "")
        raw_end = table.get("lunch_end", "")
        if raw_start == "" and raw_end == "":
            lunch_start = lunch_end = None
        else:
            lunch_start = parse_hhmm(raw_start, "schedule.lunch_start")
            lunch_end = parse_hhmm(raw_end, "schedule.lunch_end")
            if lunch_start == lunch_end:
                lunch_start = lunch_end = None
            elif lunch_start > lunch_end:
                raise ConfigError("schedule: lunch_start must be earlier than lunch_end")
            elif lunch_start < work_start or lunch_end > work_end:
                raise ConfigError("schedule: the lunch break must be inside working hours")

    pacing = _typed(table, "pacing", str, defaults.pacing, where)
    if pacing not in PACINGS:
        raise ConfigError(f"schedule.pacing must be one of {', '.join(PACINGS)}")

    # At least one stretch of the day must be long enough for a session.
    if lunch_start is not None and lunch_end is not None:
        stretches = [
            _minutes(lunch_start) - _minutes(work_start),
            _minutes(work_end) - _minutes(lunch_end),
        ]
    else:
        stretches = [_minutes(work_end) - _minutes(work_start)]
    if max(stretches) < session:
        raise ConfigError(
            f"schedule: a {session}-minute session does not fit anywhere in the working day"
        )

    return ScheduleConfig(
        work_start=work_start,
        work_end=work_end,
        workdays=tuple(sorted(set(workdays))),
        session_minutes=session,
        min_gap_minutes=gap,
        lunch_start=lunch_start,
        lunch_end=lunch_end,
        pacing=pacing,
    )


def _parse_backend(table: dict) -> BackendConfig:
    where = "backend"
    _check_keys(table, {"name", "max_attempts", *BACKENDS}, where)
    defaults = BackendConfig()
    name = _typed(table, "name", str, defaults.name, where)
    if name not in BACKENDS:
        raise ConfigError(f"backend.name must be one of {', '.join(BACKENDS)}; got {name!r}")
    max_attempts = _typed(table, "max_attempts", int, defaults.max_attempts, where)
    if max_attempts < 1:
        raise ConfigError("backend.max_attempts must be at least 1")

    claude_t = _table(table, "claude")
    _check_keys(
        claude_t,
        {"bin", "model", "permission_mode", "allowed_tools", "extra_args"},
        "backend.claude",
    )
    claude = ClaudeConfig(
        bin=_typed(claude_t, "bin", str, "claude", "backend.claude"),
        model=_typed(claude_t, "model", str, "", "backend.claude"),
        permission_mode=_typed(
            claude_t, "permission_mode", str, "acceptEdits", "backend.claude"
        ),
        allowed_tools=_str_list(
            claude_t, "allowed_tools", ClaudeConfig().allowed_tools, "backend.claude"
        ),
        extra_args=_str_list(claude_t, "extra_args", (), "backend.claude"),
    )

    codex_t = _table(table, "codex")
    _check_keys(codex_t, {"bin", "model", "sandbox", "extra_args"}, "backend.codex")
    codex = CodexConfig(
        bin=_typed(codex_t, "bin", str, "codex", "backend.codex"),
        model=_typed(codex_t, "model", str, "", "backend.codex"),
        sandbox=_typed(codex_t, "sandbox", str, "workspace-write", "backend.codex"),
        extra_args=_str_list(codex_t, "extra_args", (), "backend.codex"),
    )

    command_t = _table(table, "command")
    _check_keys(command_t, {"template", "plan_template"}, "backend.command")
    command = CommandConfig(
        template=_typed(command_t, "template", str, "", "backend.command"),
        plan_template=_typed(command_t, "plan_template", str, "", "backend.command"),
    )
    for key, template in (("template", command.template), ("plan_template", command.plan_template)):
        if template and "{prompt}" not in template and "{prompt_file}" not in template:
            raise ConfigError(
                f"backend.command.{key} must contain {{prompt}} (or {{prompt_file}})"
            )
    if name == "command" and not command.template:
        raise ConfigError(
            "backend.name is \"command\" but backend.command.template is empty. "
            "Set it to a shell command containing {prompt}."
        )

    mock_t = _table(table, "mock")
    _check_keys(mock_t, {"chunks", "work_seconds", "block_on"}, "backend.mock")
    chunks = _typed(mock_t, "chunks", int, 3, "backend.mock")
    if not 3 <= chunks <= 8:
        raise ConfigError("backend.mock.chunks must be between 3 and 8")
    block_on = mock_t.get("block_on", [])
    if not isinstance(block_on, list) or not all(
        isinstance(item, int) and not isinstance(item, bool) for item in block_on
    ):
        raise ConfigError("backend.mock.block_on must be a list of chunk numbers")
    work_seconds = _typed(mock_t, "work_seconds", (int, float), 0.0, "backend.mock")
    if work_seconds < 0:
        raise ConfigError("backend.mock.work_seconds cannot be negative")
    mock = MockConfig(chunks=chunks, work_seconds=float(work_seconds), block_on=tuple(block_on))

    return BackendConfig(
        name=name,
        max_attempts=max_attempts,
        claude=claude,
        codex=codex,
        command=command,
        mock=mock,
    )


def _parse_report(table: dict) -> ReportConfig:
    where = "report"
    _check_keys(table, {"notifiers", "language", "file"}, where)
    defaults = ReportConfig()
    notifiers = _str_list(table, "notifiers", defaults.notifiers, where)
    for name in notifiers:
        if name not in NOTIFIERS:
            raise ConfigError(
                f"report.notifiers: unknown notifier {name!r} (use {', '.join(NOTIFIERS)})"
            )
    language = _typed(table, "language", str, defaults.language, where)
    if language not in LANGUAGES:
        raise ConfigError(f"report.language must be one of {', '.join(LANGUAGES)}")
    file = _typed(table, "file", str, defaults.file, where)
    if not file.strip():
        raise ConfigError("report.file cannot be empty")
    return ReportConfig(notifiers=tuple(dict.fromkeys(notifiers)), language=language, file=file)


def _parse_time(table: dict) -> TimeConfig:
    where = "time"
    _check_keys(table, {"time_scale", "sim_start"}, where)
    scale = _typed(table, "time_scale", (int, float), 1.0, where)
    if scale <= 0:
        raise ConfigError("time.time_scale must be greater than 0")
    sim_start = _typed(table, "sim_start", str, "", where)
    if sim_start.strip():
        parse_sim_start(sim_start, datetime(2000, 1, 3))  # validate the format only
    return TimeConfig(time_scale=float(scale), sim_start=sim_start.strip())


# --------------------------------------------------------------------------
# the template written by `mouwaddaf init`

CONFIG_TEMPLATE = """\
# mouwaddaf configuration. Full reference: README.md ("Config reference").
# Webhook URLs are NOT configured here: export MOUWADDAF_SLACK_WEBHOOK and/or
# MOUWADDAF_DISCORD_WEBHOOK in the environment instead.

[schedule]
work_start = "09:00"          # first minute a session may start
work_end = "18:00"            # every session ends (and reports) before this
workdays = ["mon", "tue", "wed", "thu", "fri"]
session_minutes = 45          # length of one session; also the agent's time budget
min_gap_minutes = 30          # minimum pause between two sessions
lunch_start = "12:30"         # no session overlaps the lunch break
lunch_end = "13:30"           # set both to "" for no lunch break
pacing = "spread"             # "spread": across the workday, "asap": back to back

[backend]
name = "{backend}"            # claude | codex | command | mock
max_attempts = 3              # failed sessions per chunk before asking you for help

[backend.claude]
bin = "claude"
model = ""                    # empty: Claude Code's default model
permission_mode = "acceptEdits"
allowed_tools = ["Read", "Edit", "Write", "Glob", "Grep", "Bash"]
extra_args = []

[backend.codex]
bin = "codex"
model = ""                    # empty: Codex's default model
sandbox = "workspace-write"
extra_args = []

[backend.command]
# Any agent CLI. {{prompt}} is replaced by the shell-quoted prompt,
# {{prompt_file}} by the path of a file holding it.
template = ""                 # e.g. 'my-agent --non-interactive --prompt {{prompt}}'
plan_template = ""            # optional: a different command for planning

[backend.mock]
chunks = 3                    # how many chunks the mock planner produces (3-8)
work_seconds = 0.0            # real seconds of pretend work per session
block_on = []                 # chunk numbers on which the mock asks a question

[report]
notifiers = [{notifiers}]     # slack | discord | console | file
language = "{language}"       # en | fr | darija
file = "reports.md"           # used by the "file" notifier, relative to .mouwaddaf/

[time]
time_scale = 1.0              # 1.0 = real time. 540 = a 09:00-18:00 day in 60 seconds
sim_start = ""                # with time_scale != 1: "HH:MM" or "2026-01-05T08:50"
"""


def render_config_template(
    backend: str = "claude",
    language: str = "en",
    notifiers: tuple[str, ...] = ("console", "file"),
) -> str:
    return CONFIG_TEMPLATE.format(
        backend=backend,
        language=language,
        notifiers=", ".join(f'"{name}"' for name in notifiers),
    )
