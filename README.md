# mouwaddaf

![mouwaddaf demo: a full workday in 60 seconds](demo/demo.gif)

<sub>Recorded from [`demo/demo.sh`](demo/demo.sh): a simulated 09:00-18:00 workday with the offline mock agent. The run takes about 60 seconds; waits longer than 8 seconds are shortened in the GIF.</sub>

**mouwaddaf** (موظف, "employee") is a pacing layer for coding agents. It makes an
agent work on a task the way a human employee would: in spaced sessions across
the workday, keeping a written journal, and sending a progress report after
every session that you can forward to your manager (your N+1).

- One small chunk of the task per session, inside your working hours, never over lunch.
- Every session starts cold: it knows the task, the plan and the journal, nothing else.
- Work is committed to a `mouwaddaf/<slug>` branch. Never your branch, never pushed.
- After each session: a report to Slack, Discord, the console or a file, ending
  with a "For your N+1" paragraph in plain words.
- If the agent is stuck it asks you a question and waits for `mouwaddaf answer`.
- `mouwaddaf inspect` shows the true timeline: how long the agent really worked
  against how long it waited.

Works with Claude Code, Codex CLI, any other agent that has a command line, and
an offline mock agent for trying it out. Python 3.11+, no dependencies.

## Contents

- [Install](#install)
- [5-minute quickstart](#5-minute-quickstart)
- [How it works](#how-it-works)
- [Commands](#commands)
- [Reports](#reports)
  - [Slack webhook setup](#slack-webhook-setup)
  - [Discord webhook setup](#discord-webhook-setup)
- [Agent backends](#agent-backends)
  - [Claude Code](#claude-code)
  - [Codex CLI](#codex-cli)
  - [Any other agent: `command`](#any-other-agent-command)
  - [`mock`](#mock)
- [Running it unattended (cron)](#running-it-unattended-cron)
- [Editors: VS Code, Cursor, Windsurf](#editors-vs-code-cursor-windsurf)
- [Config reference](#config-reference)
- [Design choices](#design-choices)
- [Development](#development)

## Install

You need Python 3.11 or newer and git.

```bash
git clone https://github.com/SoufElhabti/mouwaddaf
cd mouwaddaf
pipx install .
```

or straight from GitHub:

```bash
pipx install git+https://github.com/SoufElhabti/mouwaddaf
```

`pip install .` in a virtual environment works too. Check it:

```bash
mouwaddaf --version
```

## 5-minute quickstart

This uses the offline `mock` agent, so it needs no account and no API key. To
see a whole workday in one minute first, run `bash demo/demo.sh` from a clone.

**1. Initialise** (in any git repository with at least one commit):

```bash
cd your-project
mouwaddaf init --backend mock
```

This creates `.mouwaddaf/` with `config.toml`, `task.md`, `plan.json` and
`journal.jsonl`. The directory is kept out of git through `.git/info/exclude`;
your `.gitignore` is not touched.

**2. Give it a task:**

```bash
mouwaddaf start "Add a /health endpoint with tests"
```

```text
Asking the agent to split the task into chunks...
Task:   Add a /health endpoint with tests
Branch: mouwaddaf/add-a-health-endpoint-with-tests (from main at 82bb88f)
Plan:   3 chunks, one session each
  1. Mon 09:00  Set up the groundwork
  2. Mon 13:30  Build the core piece
  3. Mon 17:15  Cover the edge cases
```

**3. Let it work.** Either keep a foreground loop running:

```bash
mouwaddaf run
```

or let cron call `mouwaddaf tick` (see [cron](#running-it-unattended-cron)).
Sessions only start at their scheduled time, inside working hours. If you do
not want to wait for tomorrow morning to see something happen, set
`time_scale = 540.0` in `.mouwaddaf/config.toml`: a 09:00-18:00 day then takes
60 seconds.

**4. Check on it** at any time:

```bash
mouwaddaf status
```

```text
Task:     Add a /health endpoint with tests
Branch:   mouwaddaf/add-a-health-endpoint-with-tests
Progress: [########----------------] 1/3 chunks done

  [x] 1. Set up the groundwork                         done    150c8c6
  [>] 2. Build the core piece                          next    Mon 13:30
  [ ] 3. Cover the edge cases                          later   Mon 17:15

Now:      Mon 10:30 - reading the newspaper
Next:     session at Mon 13:30 (in 3h 00m)
```

**5. Answer** if it asks you something (the question arrives as a report):

```bash
mouwaddaf answer "Keep the current behaviour for existing users."
```

**6. Review the work** when it is done. It is on its own branch:

```bash
git log --oneline main..mouwaddaf/add-a-health-endpoint-with-tests
git diff main...mouwaddaf/add-a-health-endpoint-with-tests
mouwaddaf inspect
```

To use a real agent, set `[backend] name` to `claude` or `codex`
(see [Agent backends](#agent-backends)); to get the reports in a channel, see
[Slack](#slack-webhook-setup) and [Discord](#discord-webhook-setup).

## How it works

1. **`mouwaddaf init`** creates `.mouwaddaf/` in the current git repository.
2. **`mouwaddaf start "<task>"`** asks the agent backend to split the task into
   3 to 8 small chunks. The reply must be strict JSON and is validated; an
   invalid reply is sent back with the reason, up to three times. One session
   per chunk is then scheduled inside the configured working hours.
3. **Each session starts cold.** It reads only `task.md`, `plan.json` and
   `journal.jsonl`, and does exactly one chunk. No conversation is resumed and
   nothing is remembered between sessions except what is in those files. When
   the agent finishes, mouwaddaf turns everything it changed into exactly one
   commit on `mouwaddaf/<slug>`, appends an entry to the journal, then sends a
   report.
4. **If the agent is blocked** it sends a question instead and waits. Nothing
   runs until you `mouwaddaf answer "<text>"`; the next session then gets your
   answer.
5. **`mouwaddaf run`** is a foreground loop; **`mouwaddaf tick`** runs one due
   session and exits. Between sessions, `mouwaddaf status` shows the agent
   "reading the newspaper".

### Where the work happens

Sessions run in a dedicated git worktree at `.mouwaddaf/worktree`, with the
branch `mouwaddaf/<slug>` checked out. Your own checkout, your current branch
and your uncommitted files are never touched, so you can keep working in the
same repository while the agent does its sessions.

- mouwaddaf never commits to any branch that does not start with `mouwaddaf/`.
- mouwaddaf never runs `git push`. During agent sessions `git push` is also
  disabled for the agent through a `pre-push` hook that exists only in the
  agent's environment (your own pushes are unaffected).
- The webhook environment variables are removed from the agent's environment.

### What a failed session does

A session that crashes, runs past its time budget, or ends without a usable
result is recorded as failed: its partial changes are discarded, the report
says plainly that nothing was completed, and the same chunk is retried in the
next slot. After `max_attempts` failures in a row (default 3) the agent stops
and asks you how to proceed.

## Commands

| Command | What it does |
| --- | --- |
| `mouwaddaf init [--backend B] [--language L] [--notifiers a,b] [--force]` | Create `.mouwaddaf/`. `--force` rewrites `config.toml` only. |
| `mouwaddaf start "<task>" [--force]` | Plan and schedule a task. Without a task argument, uses `.mouwaddaf/task.md`. `--force` abandons an unfinished task. |
| `mouwaddaf run` | Foreground loop until the task is done. Ctrl-C is safe. |
| `mouwaddaf tick` | Run one due session, if any, and exit 0. Made for cron. |
| `mouwaddaf status [--json]` | Progress, schedule, and what the agent is doing now. |
| `mouwaddaf inspect [--json]` | The true timeline: real agent time vs. waiting time per session. |
| `mouwaddaf answer "<text>"` | Answer the agent's question and unblock it. |

`-C DIR` before the command runs it as if started in `DIR`.

`mouwaddaf inspect` after the demo:

```text
True timeline: Add a /health endpoint with tests
Branch mouwaddaf/add-a-health-endpoint-with-tests - 3/3 chunks done

 #  chunk                           started    waited before  agent worked  outcome
-----------------------------------------------------------------------------------
 1  1. Set up the groundwork        Mon 09:00        10m 04s          0.6s  done  150c8c6
 2  2. Build the core piece         Mon 13:30         4h 24m          0.6s  blocked
 3  2. Build the core piece         Mon 14:06        30m 27s          0.6s  done  1e63b57
    (of that wait, 21m 41s was spent waiting for your answer)
 4  3. Cover the edge cases         Mon 17:15         3h 03m          0.6s  done  03df96e
-----------------------------------------------------------------------------------
Agent really worked: 2.4s (real time, 4 session(s))
Waiting in between:  8h 08m of workday time
                     (time_scale 540: that wait took 54s of real time)
Share of the elapsed time the agent was actually working: 4.2%
```

## Reports

After every session each configured notifier receives a report with three parts:

```text
== mouwaddaf · Session report · Mon 5 Jan, 09:05 ==
Task: Add a /health endpoint with tests
Session 1 · Step 1/3: Set up the groundwork
Progress: 1 of 3 steps done

(a) What was done this session
Completed step 1 of 3: Set up the groundwork. Added mouwaddaf_mock/chunk-01.md and
recorded the step in WORKLOG.md.
Commit: 150c8c6 (branch mouwaddaf/add-a-health-endpoint-with-tests)
Files touched:
  - WORKLOG.md (added)
  - mouwaddaf_mock/chunk-01.md (added)

(b) What's next
Continue with the following step of the plan.
Next session: Mon 5 Jan, 13:30, step 2 of 3: Build the core piece
No question for you.

(c) For your N+1
Step 1 of 3 is finished: Set up the groundwork. The work is saved and everything is
on track.
```

- **(a)** is about that session only. The commit hash and the file list are
  read from git, not from what the agent says, so a report cannot list work
  that was not done in that session. If nothing was committed, it says so.
- **(b)** has the agent's suggestion, the next scheduled session, and any
  question for you.
- **(c)** is two or three plain sentences. The agent is asked to write them
  without jargon; if what it writes is empty or contains file names, code or
  commit hashes, mouwaddaf replaces it with plain factual sentences. Longer
  text is cut to three sentences.

Notifiers are chosen in `config.toml`:

```toml
[report]
notifiers = ["slack", "discord", "console", "file"]
language = "en"        # en | fr | darija
```

| Notifier | Where the report goes |
| --- | --- |
| `slack` | Slack incoming webhook (Block Kit message). |
| `discord` | Discord webhook. Reports over 2000 characters are split into several messages. |
| `console` | Standard output of `mouwaddaf run` / `mouwaddaf tick`. |
| `file` | Appended to `.mouwaddaf/reports.md` (change with `report.file`). |

No report is sent outside working hours: sessions only run inside them, and
`mouwaddaf start` itself sends nothing.

**Webhook URLs come from environment variables only.** They are never written
to `config.toml`, the journal, the reports file or any log, and a `config.toml`
that contains a webhook URL is rejected. If a variable is missing the report is
skipped for that notifier and the journal records that it was not delivered.

### Slack webhook setup

1. Open <https://api.slack.com/apps>, choose **Create New App**, then **From scratch**.
   Name it (for example "mouwaddaf") and pick your workspace.
2. In the app's settings open **Incoming Webhooks** and switch **Activate
   Incoming Webhooks** on.
3. Click **Add New Webhook to Workspace**, choose the channel, and allow it.
4. Copy the webhook URL (it starts with `https://hooks.slack.com/services/`) and
   export it in the shell that runs mouwaddaf:

   ```bash
   export MOUWADDAF_SLACK_WEBHOOK="https://hooks.slack.com/services/T000/B000/XXXX"
   ```

5. Add `"slack"` to `report.notifiers` in `.mouwaddaf/config.toml`.

### Discord webhook setup

1. In Discord open **Server Settings**, then **Integrations**, then **Webhooks**
   (you need the Manage Webhooks permission).
2. Click **New Webhook**, name it, and choose the channel.
3. Click **Copy Webhook URL** and export it:

   ```bash
   export MOUWADDAF_DISCORD_WEBHOOK="https://discord.com/api/webhooks/123456/XXXX"
   ```

4. Add `"discord"` to `report.notifiers` in `.mouwaddaf/config.toml`.

Reports are posted with mentions disabled, so text written by an agent can
never ping `@everyone`.

To try either notifier without a real webhook, run the local receiver from this
repository and point the variables at it:

```bash
python3 demo/webhook_receiver.py --port 8765
export MOUWADDAF_SLACK_WEBHOOK=http://127.0.0.1:8765/slack/test
export MOUWADDAF_DISCORD_WEBHOOK=http://127.0.0.1:8765/discord/test
```

## Agent backends

Set the backend in `.mouwaddaf/config.toml`:

```toml
[backend]
name = "claude"     # claude | codex | command | mock
```

Whatever the backend, the agent is asked to end its reply with a small JSON
object (`status`, `summary`, `next`, `question`, `manager_summary`). mouwaddaf
does the committing; the agent is told not to commit, switch branch or push.

### Claude Code

1. Install Claude Code and sign in once (see the
   [Claude Code documentation](https://code.claude.com/docs)):

   ```bash
   npm install -g @anthropic-ai/claude-code
   claude          # then follow the login prompt, or set ANTHROPIC_API_KEY
   ```

2. Select it:

   ```toml
   [backend]
   name = "claude"

   [backend.claude]
   bin = "claude"
   model = ""                         # empty: Claude Code's default; or "sonnet", "opus", ...
   permission_mode = "acceptEdits"
   allowed_tools = ["Read", "Edit", "Write", "Glob", "Grep", "Bash"]
   extra_args = []                    # e.g. ["--max-budget-usd", "5"]
   ```

mouwaddaf runs, with the prompt on standard input:

```text
claude -p --output-format json --no-session-persistence \
       --permission-mode acceptEdits --allowedTools Read,Edit,Write,Glob,Grep,Bash
```

Planning uses `--permission-mode plan --allowedTools Read,Glob,Grep`, so it can
read the repository but not change it. These flags were checked against
`claude --help` (Claude Code 2.1); if a future version renames one, adjust with
`extra_args` or use the `command` backend.

Headless sessions cannot ask you for permission, so anything not allowed is
denied. The default lets the agent edit files and run shell commands in the
worktree. To be stricter, narrow `allowed_tools`, for example
`["Read", "Edit", "Write", "Glob", "Grep", "Bash(pytest *)", "Bash(git status *)"]`.

### Codex CLI

1. Install Codex and sign in once:

   ```bash
   npm install -g @openai/codex
   codex login     # or set CODEX_API_KEY
   ```

2. Select it:

   ```toml
   [backend]
   name = "codex"

   [backend.codex]
   bin = "codex"
   model = ""                         # empty: Codex's default model
   sandbox = "workspace-write"        # read-only | workspace-write | danger-full-access
   extra_args = []
   ```

mouwaddaf runs, with the prompt on standard input:

```text
codex exec --sandbox workspace-write --ephemeral --skip-git-repo-check \
           --color never --output-last-message <tmpfile> -
```

Planning uses `--sandbox read-only`. The flags were checked against
`codex exec --help` (codex-cli 0.179). With the `workspace-write` sandbox Codex
can edit files in the worktree but cannot write to the repository's `.git`
directory; that is fine, because mouwaddaf makes the commit after the session.

### Any other agent: `command`

Any agent with a command line works through a shell template:

```toml
[backend]
name = "command"

[backend.command]
template = 'my-agent --non-interactive --prompt {prompt}'
plan_template = ""        # optional: a different command for planning
```

- `{prompt}` is replaced by the prompt, shell-quoted (you do not add quotes).
- `{prompt_file}` is replaced by the path of a temporary file holding the
  prompt, for tools that read a file or have short argument limits.
- `{mode}` is `plan` or `work`.

The command runs in the session worktree. Its standard output is taken as the
agent's reply, so it must print the agent's final message (ending with the JSON
result the prompt asks for). A non-zero exit status fails the session.

### `mock`

Deterministic and offline. It plans `chunks` fixed steps; each session adds
`mouwaddaf_mock/chunk-NN.md` and appends a line to `WORKLOG.md`. With
`block_on = [2]` it asks a question on chunk 2 until you answer. It is what the
tests and the demo use, and the easiest way to try reports and scheduling.

## Running it unattended (cron)

`mouwaddaf tick` does at most one session and exits 0, also when nothing is
due. Calling it every few minutes is enough:

```cron
*/5 * * * * cd /path/to/your-project && . "$HOME/.config/mouwaddaf.env" && mouwaddaf tick >> .mouwaddaf/cron.log 2>&1
```

where `~/.config/mouwaddaf.env` (mode `600`, outside the repository) exports
the webhook variables and anything the agent CLI needs (`PATH`, API keys). Two
ticks never overlap: a lock makes the second one exit immediately. A tick that
arrives outside working hours runs nothing and sends nothing.

## Editors: VS Code, Cursor, Windsurf

The repository ships [`.vscode/tasks.json`](.vscode/tasks.json) with
`mouwaddaf: start`, `tick`, `status`, `inspect`, `run` and `answer` tasks. Copy
it into your project's `.vscode/` folder (or merge the tasks into yours), then
use **Terminal > Run Task...**. Cursor and Windsurf read the same file. `start`
and `answer` prompt for their text.

## Config reference

`.mouwaddaf/config.toml`. Every key is optional; unknown keys are an error.

### `[schedule]`

| Key | Default | Meaning |
| --- | --- | --- |
| `work_start` | `"09:00"` | First minute a session may start. |
| `work_end` | `"18:00"` | Every session ends, and reports, before this. |
| `workdays` | `["mon", "tue", "wed", "thu", "fri"]` | Days sessions may run. |
| `session_minutes` | `45` | Session length. Also the agent's time budget: an agent still running one minute before the end of its session is stopped and the session counts as failed. The last minute is kept for the commit and the report. |
| `min_gap_minutes` | `30` | Minimum pause between the end of one session and the start of the next. |
| `lunch_start` | `"12:30"` | No session overlaps the lunch break. |
| `lunch_end` | `"13:30"` | Set both lunch keys to `""` for no break. |
| `pacing` | `"spread"` | `"spread"`: space the sessions across the workday. `"asap"`: back to back with the minimum gap. |

Times are local time, 24-hour `"HH:MM"`.

### `[backend]`

| Key | Default | Meaning |
| --- | --- | --- |
| `name` | `"claude"` | `claude`, `codex`, `command` or `mock`. |
| `max_attempts` | `3` | Failed sessions in a row on one chunk before the agent asks you for help. |
| `claude.bin` | `"claude"` | Claude Code executable. |
| `claude.model` | `""` | Passed as `--model` when not empty. |
| `claude.permission_mode` | `"acceptEdits"` | Passed as `--permission-mode` for working sessions. |
| `claude.allowed_tools` | `["Read", "Edit", "Write", "Glob", "Grep", "Bash"]` | Passed as `--allowedTools`. |
| `claude.extra_args` | `[]` | Extra arguments appended to the command line. |
| `codex.bin` | `"codex"` | Codex executable. |
| `codex.model` | `""` | Passed as `--model` when not empty. |
| `codex.sandbox` | `"workspace-write"` | Passed as `--sandbox` for working sessions. |
| `codex.extra_args` | `[]` | Extra arguments placed before the prompt. |
| `command.template` | `""` | Shell template containing `{prompt}` or `{prompt_file}`. Required for the `command` backend. |
| `command.plan_template` | `""` | Optional separate template for planning. |
| `mock.chunks` | `3` | Chunks the mock planner produces (3 to 8). |
| `mock.work_seconds` | `0.0` | Real seconds of pretend work per session. |
| `mock.block_on` | `[]` | Chunk numbers on which the mock asks a question. |

### `[report]`

| Key | Default | Meaning |
| --- | --- | --- |
| `notifiers` | `["console", "file"]` | Any of `slack`, `discord`, `console`, `file`. |
| `language` | `"en"` | `en`, `fr` or `darija`. Used for the report and for what the agent is asked to write. |
| `file` | `"reports.md"` | Target of the `file` notifier, relative to `.mouwaddaf/` (absolute paths allowed). |

### `[time]`

| Key | Default | Meaning |
| --- | --- | --- |
| `time_scale` | `1.0` | Workday seconds per real second. `1.0` is real time. `540.0` makes a 09:00-18:00 day last 60 seconds: (working day in seconds) / (seconds you want it to take). |
| `sim_start` | `""` | With a `time_scale` other than 1: the workday time the simulated clock starts at, as `"HH:MM"` (today) or a full date-time such as `"2026-01-05T08:50"`. Empty: start from the real current time. |

`time_scale` is for demos and tests. The session time budget is scaled with it,
so use it with the `mock` backend rather than a real agent.

### Environment variables

| Variable | Used for |
| --- | --- |
| `MOUWADDAF_SLACK_WEBHOOK` | Slack incoming webhook URL. |
| `MOUWADDAF_DISCORD_WEBHOOK` | Discord webhook URL. |

### Files in `.mouwaddaf/`

| File | Content |
| --- | --- |
| `config.toml` | The settings above. |
| `task.md` | The task. You can add detail here at any time; the next session reads it. |
| `plan.json` | The chunks, their status and their schedule. |
| `journal.jsonl` | Append-only log, one JSON object per line: plans, sessions, answers, report deliveries. |
| `reports.md` | Reports from the `file` notifier. |
| `worktree/` | The git worktree sessions run in. |
| `state.json`, `lock`, `hooks/` | Simulated-clock anchor, the session lock, the agent's push guard. |

## Design choices

Choices made where the idea left room, and why.

- **A dedicated worktree, not your checkout.** Sessions run in
  `.mouwaddaf/worktree`. Switching branches under a developer who is working
  in the same repository would be the fastest way to lose their trust.
- **mouwaddaf commits, the agent does not.** One session, one commit, with a
  predictable message (`mouwaddaf(2/5): <chunk title>`). If the agent commits
  anyway, its commits are folded into that one. A session that changes nothing
  makes no commit and the report says so.
- **A blocked session keeps its partial work** as a `wip` commit; a failed
  session's changes are discarded.
- **`.mouwaddaf/` is excluded through `.git/info/exclude`,** so nothing in it
  is committed by accident and your `.gitignore` stays yours.
- **Chunks run strictly in order, one task at a time.** `start --force`
  abandons an unfinished task; its branch is kept.
- **`spread` pacing by default.** Sessions are spaced as widely as the day
  allows without needing more days than back-to-back sessions would.
- **A session that starts a little late still runs,** with a shorter budget so
  that it ends on time (late by up to a third of a session, at most 15
  minutes). Later than that, it moves to the next free slot.
- **`start` sends no report.** It can be run at any hour, and no report may
  leave outside working hours. The first report comes after the first session.
- **Strict in, strict out.** The plan must be exactly one JSON object with
  3 to 8 `{title, description}` chunks. A session whose result cannot be read
  is a failed session, never a success.
- **The N+1 paragraph is guarded.** Agent text that looks like jargon is
  replaced by plain factual sentences rather than forwarded.
- **Darija is written in Latin script** (`kay9ra l-jarida`), as it is usually
  typed in chat, and to match the project's own name.
- **One clock.** Every time read and every sleep goes through one injectable
  clock (`mouwaddaf/clock.py`); a test enforces it. Times are naive local time.
- **Agent time is measured in real seconds,** waiting in workday time.
  `inspect` shows both and never mixes them.
- **Standard library only,** on Linux and macOS. Windows is untested; use WSL.

## Development

```bash
git clone https://github.com/SoufElhabti/mouwaddaf
cd mouwaddaf
python3 -m pip install -e ".[dev]"   # or just: pip install pytest
pytest
```

The tests need no network and no API keys. They cover plan validation,
scheduling (hours, gaps, lunch), the journal, each notifier's payload,
cold-start behaviour, every backend's command line, and an end-to-end run: a
temporary git repository, the mock backend, a fake clock and a local HTTP
server standing in for Slack and Discord.

The demo:

```bash
bash demo/demo.sh          # about a minute; needs only git and Python 3.11+
bash demo/record.sh        # re-record demo/demo.gif (needs asciinema and agg)
```

## Licence

MIT. See [LICENSE](LICENSE).
