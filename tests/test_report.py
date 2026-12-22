"""Reports: three parts, facts from git, a forward-ready paragraph."""

from __future__ import annotations

import pytest

from mouwaddaf import i18n
from mouwaddaf.config import LANGUAGES
from mouwaddaf.report import (
    build_report,
    looks_jargony,
    manager_paragraph,
    split_sentences,
)

from .helpers import BRANCH, COMMIT, sample_entry, sample_plan, sample_report

FALLBACK = ["Step one is finished.", "Two of three steps are done.", "The next step is tomorrow."]


def test_report_has_the_three_parts_in_order():
    text = sample_report().render_text()
    a = text.index("(a) What was done this session")
    b = text.index("(b) What's next")
    c = text.index("(c) For your N+1")
    assert a < b < c


def test_part_a_has_the_summary_commit_hash_and_files():
    report = sample_report()
    text = report.render_text()
    part_a = text[text.index("(a)") : text.index("(b)")]
    assert "Added the login form and its validation." in part_a
    assert f"Commit: {COMMIT[:7]} (branch {BRANCH})" in part_a
    assert "app/login.py (added)" in part_a
    assert "app/routes.py (modified)" in part_a


def test_part_b_has_the_next_step_and_no_question():
    text = sample_report().render_text()
    part_b = text[text.index("(b)") : text.index("(c)")]
    assert "Connect the form to the server." in part_b
    assert "Next session: Mon 5 Jan, 13:30, step 2 of 3: Step 2 title" in part_b
    assert "No question for you." in part_b


def test_part_c_is_the_managers_paragraph():
    report = sample_report()
    text = report.render_text()
    assert text.endswith(
        "(c) For your N+1\nThe sign-in screen now exists. Next we connect it to the accounts."
    )
    assert report.kind == "progress"


def test_question_report():
    plan = sample_plan(done=0)
    plan.chunks[0].status = "blocked"
    report = build_report(
        plan,
        sample_entry(
            status="blocked",
            summary="I read the code and need a decision.",
            next="",
            question="Should old sessions stay valid?",
            manager_summary="",
            commit=None,
            files=[],
            done_after=0,
        ),
        "en",
    )
    text = report.render_text()
    assert report.kind == "question"
    assert "Question from your agent" in text
    assert "Question for you: Should old sessions stay valid?" in text
    assert 'Answer with: mouwaddaf answer "..."' in text
    assert "Work is paused until you answer." in text
    assert "No commit: no file was changed in this session." in text
    assert len(split_sentences(report.manager_text)) == 2


def test_failure_report_claims_nothing():
    report = build_report(
        sample_plan(done=0),
        sample_entry(
            status="failed",
            summary="",
            next="",
            manager_summary="",
            commit=None,
            files=[],
            error="claude: ran past the session's time budget (2700s) and was stopped",
            done_after=0,
        ),
        "en",
    )
    text = report.render_text()
    assert report.kind == "failure"
    assert "Nothing was completed in this session" in text
    assert "ran past the session's time budget" in text
    assert "Commit:" not in text and "Files touched" not in text
    assert "The same step will be tried again in the next session." in text
    assert 2 <= len(split_sentences(report.manager_text)) <= 3


def test_final_report_says_the_task_is_complete():
    plan = sample_plan(done=3)
    report = build_report(
        plan, sample_entry(session=3, chunk_id=3, chunk_title="Step 3 title", done_after=3), "en"
    )
    text = report.render_text()
    assert report.kind == "final"
    assert "task complete" in text
    assert f"The plan is complete: every step is done. The work is on the branch {BRANCH}" in text
    assert "Next session" not in text


def test_long_file_lists_are_capped():
    files = [{"status": "M", "path": f"src/file_{n}.py"} for n in range(30)]
    text = sample_report(files=files).render_text()
    assert "src/file_19.py" in text and "src/file_20.py" not in text
    assert "... and 10 more" in text


def test_report_only_describes_its_own_session():
    """A report is a function of one journal entry: other sessions cannot leak in."""
    plan = sample_plan(done=2)
    first = sample_entry()
    second = sample_entry(
        session=2,
        chunk_id=2,
        chunk_title="Step 2 title",
        summary="Connected the form to the server.",
        commit="f" * 40,
        files=[{"status": "M", "path": "app/server.py"}],
        done_after=2,
    )
    text = build_report(plan, second, "en").render_text()
    assert "Connected the form to the server." in text and "app/server.py" in text
    assert "fffffff" in text
    assert first["summary"] not in text
    assert "app/login.py" not in text and COMMIT[:7] not in text


# ---- the N+1 paragraph


def test_good_agent_text_is_used_as_is():
    text = "The sign-in screen works. Customers can now log in."
    assert manager_paragraph(text, FALLBACK) == text


def test_missing_text_falls_back_to_facts():
    assert manager_paragraph("", FALLBACK) == " ".join(FALLBACK)
    assert manager_paragraph(None, FALLBACK) == " ".join(FALLBACK)


def test_more_than_three_sentences_are_trimmed():
    text = "One thing. Two things. Three things. Four things. Five things."
    assert manager_paragraph(text, FALLBACK) == "One thing. Two things. Three things."


def test_a_single_sentence_is_topped_up_to_two():
    result = manager_paragraph("The sign-in screen works", FALLBACK)
    assert result == "The sign-in screen works. Two of three steps are done."


@pytest.mark.parametrize(
    "text",
    [
        "Refactored auth/session.py to use the new store. It works.",
        "Fixed the bug in commit 3f2a9bc1. All good.",
        "Renamed get_user_by_id for clarity. Tests pass.",
        "Called validate() on every request. It is faster now.",
        "Added the /health route. It returns ok.",
        "See https://example.com/pr/12 for details. It is merged.",
        "Changed Map<String, User> handling. Done.",
    ],
)
def test_jargon_is_replaced_by_plain_facts(text):
    assert looks_jargony(text)
    assert manager_paragraph(text, FALLBACK) == " ".join(FALLBACK)


@pytest.mark.parametrize(
    "text",
    [
        "The sign-in screen works. Customers can now log in.",
        "We finished step 2 of 5 today. The work is on track for Friday.",
        "L'écran de connexion fonctionne. Les clients peuvent se connecter.",
        "Salina l-marhala 2 men 5. Kolchi ghadi mezyan.",
    ],
)
def test_plain_text_is_not_mistaken_for_jargon(text):
    assert not looks_jargony(text)


def test_backticks_are_removed():
    assert "`" not in manager_paragraph("The `login` screen works. It is ready.", FALLBACK)


@pytest.mark.parametrize("status", ["done", "blocked", "failed"])
@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("agent_text", ["", "One. Two. Three. Four.", "Just one sentence"])
def test_the_paragraph_is_always_two_or_three_sentences(status, language, agent_text):
    plan = sample_plan(done=1 if status == "done" else 0)
    entry = sample_entry(
        status=status,
        manager_summary=agent_text,
        question="Which one?" if status == "blocked" else "",
        error="it broke" if status == "failed" else "",
    )
    report = build_report(plan, entry, language)
    assert 2 <= len(split_sentences(report.manager_text)) <= 3


# ---- languages


def test_every_string_exists_in_every_language():
    for key in i18n.all_keys():
        assert i18n.languages_for(key) == set(LANGUAGES), f"{key} is missing a translation"


@pytest.mark.parametrize(
    "language, done_heading, next_heading, manager_heading, when",
    [
        ("en", "What was done this session", "What's next", "For your N+1", "Mon 5 Jan, 09:12"),
        ("fr", "Ce qui a été fait pendant cette session", "La suite", "Pour votre N+1", "lundi 5 janvier, 09:12"),
        ("darija", "Chnou tdar f had session", "Chnou jay men be3d", "L N+1 dyalek", "Tnin 5 yanayer, 09:12"),
    ],
)
def test_reports_are_localised(language, done_heading, next_heading, manager_heading, when):
    text = sample_report(language).render_text()
    assert f"(a) {done_heading}" in text
    assert f"(b) {next_heading}" in text
    assert f"(c) {manager_heading}" in text
    assert when in text
    if language != "en":
        assert "What was done" not in text and "Next session" not in text


def test_unknown_language_falls_back_to_english():
    assert i18n.t("section.manager", "tlh") == "For your N+1"
