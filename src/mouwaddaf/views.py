"""Text rendering for ``mouwaddaf status`` and ``mouwaddaf inspect``."""

from __future__ import annotations

from datetime import datetime

BAR_WIDTH = 24


def fmt_duration(seconds: float) -> str:
    """Human-sized durations: ``0.6s``, ``42s``, ``5m 03s``, ``2h 14m``, ``3d 4h``."""
    seconds = max(0.0, float(seconds))
    if seconds < 10:
        return f"{seconds:.1f}s"
    whole = int(round(seconds))
    if whole < 60:
        return f"{whole}s"
    minutes, secs = divmod(whole, 60)
    if minutes < 60:
        return f"{minutes}m {secs:02d}s"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}h {minutes:02d}m"
    days, hours = divmod(hours, 24)
    return f"{days}d {hours}h"


def _when(value: str | None) -> str:
    return datetime.fromisoformat(value).strftime("%a %H:%M") if value else "-"


def _clip(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


def render_status(data: dict) -> str:
    if data["state"] == "no-task":
        return 'mouwaddaf: no task yet. Run `mouwaddaf start "<task>"`.'
    done, total = data["done"], data["total"]
    filled = round(BAR_WIDTH * done / total) if total else 0
    bar = "#" * filled + "-" * (BAR_WIDTH - filled)
    lines = [
        f"Task:     {data['task'].splitlines()[0]}",
        f"Branch:   {data['branch']}",
        f"Progress: [{bar}] {done}/{total} chunks done",
        "",
    ]
    next_id = next((c["id"] for c in data["chunks"] if c["status"] != "done"), None)
    for chunk in data["chunks"]:
        if chunk["status"] == "done":
            mark, note = "[x]", f"done    {chunk['commit'][:7] if chunk['commit'] else 'no commit'}"
        elif chunk["status"] == "blocked":
            mark, note = "[?]", "waiting for your answer"
        elif chunk["id"] == next_id:
            mark, note = "[>]", f"next    {_when(chunk['scheduled_at'])}"
        else:
            mark, note = "[ ]", f"later   {_when(chunk['scheduled_at'])}"
        lines.append(f"  {mark} {chunk['id']}. {_clip(chunk['title'], 44):<44}  {note}")
    lines.append("")
    now = datetime.fromisoformat(data["now"])
    lines.append(f"Now:      {now:%a %H:%M} - {data['activity']}")
    if data["state"] == "idle" and data.get("next_session_at") and data["next_in_seconds"]:
        lines.append(
            f"Next:     session at {_when(data['next_session_at'])} "
            f"(in {fmt_duration(data['next_in_seconds'])})"
        )
    if data.get("question"):
        lines.append(f"Question: {data['question']}")
        lines.append('          Answer with: mouwaddaf answer "..."')
    return "\n".join(lines)


def render_inspect(data: dict) -> str:
    if data["state"] == "no-task":
        return 'mouwaddaf: no task yet. Run `mouwaddaf start "<task>"`.'
    lines = [
        f"True timeline: {data['task'].splitlines()[0]}",
        f"Branch {data['branch']} - {data['done']}/{data['total']} chunks done",
        "",
    ]
    if not data["sessions"]:
        lines.append("No session has run yet.")
        return "\n".join(lines)
    header = (
        f"{'#':>2}  {'chunk':<30}  {'started':<9}  {'waited before':>13}  "
        f"{'agent worked':>12}  outcome"
    )
    lines += [header, "-" * len(header)]
    for row in data["sessions"]:
        outcome = row["status"]
        if row["commit"]:
            outcome += f"  {row['commit'][:7]}"
        title = _clip(f"{row['chunk_id']}. {row['chunk_title']}", 30)
        lines.append(
            f"{row['session']:>2}  {title:<30}  {_when(row['started_at']):<9}  "
            f"{fmt_duration(row['waited_seconds']):>13}  "
            f"{fmt_duration(row['agent_seconds']):>12}  {outcome}"
        )
        if row["waited_for_answer_seconds"] > 0:
            lines.append(
                f"    (of that wait, {fmt_duration(row['waited_for_answer_seconds'])} "
                "was spent waiting for your answer)"
            )
    totals = data["totals"]
    lines += [
        "-" * len(header),
        f"Agent really worked: {fmt_duration(totals['agent_seconds'])} (real time, "
        f"{len(data['sessions'])} session(s))",
        f"Waiting in between:  {fmt_duration(totals['waited_seconds'])} of workday time",
    ]
    scales = {row["time_scale"] for row in data["sessions"]}
    if scales != {1.0}:
        scale = max(scales)
        lines.append(
            f"                     (time_scale {scale:g}: that wait took "
            f"{fmt_duration(totals['waited_real_seconds'])} of real time)"
        )
    lines.append(
        f"Share of the elapsed time the agent was actually working: "
        f"{totals['agent_share'] * 100:.1f}%"
    )
    return "\n".join(lines)
