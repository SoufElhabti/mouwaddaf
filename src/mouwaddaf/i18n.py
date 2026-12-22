"""Every user-facing string of a report, in English, French and Darija.

Darija (Moroccan Arabic) is written in the Latin script with the usual chat
digits (3 = ع, 7 = ح, 9 = ق), the way it is commonly typed in Slack and
Discord, and in keeping with the project's own name.
"""

from __future__ import annotations

from datetime import datetime

LANGUAGE_NAMES = {
    "en": "English",
    "fr": "French",
    "darija": "Moroccan Darija written in Latin script (e.g. \"khdemt 3la...\")",
}

_STRINGS: dict[str, dict[str, str]] = {
    # ---- report headings
    "title.progress": {
        "en": "Session report",
        "fr": "Rapport de session",
        "darija": "Rapport dyal session",
    },
    "title.question": {
        "en": "Question from your agent",
        "fr": "Question de votre agent",
        "darija": "Sou2al men l-agent dyalek",
    },
    "title.failure": {
        "en": "Session did not complete",
        "fr": "Session non aboutie",
        "darija": "Session ma kemlatch",
    },
    "title.final": {
        "en": "Final session report: task complete",
        "fr": "Rapport de session final : tâche terminée",
        "darija": "Rapport lekher: l-khedma salat",
    },
    "label.task": {"en": "Task", "fr": "Tâche", "darija": "L-khedma"},
    "label.session": {"en": "Session", "fr": "Session", "darija": "Session"},
    "label.chunk": {"en": "Step", "fr": "Étape", "darija": "Marhala"},
    "label.progress": {"en": "Progress", "fr": "Avancement", "darija": "Taqaddoum"},
    "progress.value": {
        "en": "{done} of {total} steps done",
        "fr": "{done} étape(s) sur {total} terminée(s)",
        "darija": "{done} men {total} dyal l-marahil salaw",
    },
    "section.done": {
        "en": "What was done this session",
        "fr": "Ce qui a été fait pendant cette session",
        "darija": "Chnou tdar f had session",
    },
    "section.next": {
        "en": "What's next",
        "fr": "La suite",
        "darija": "Chnou jay men be3d",
    },
    "section.manager": {
        "en": "For your N+1",
        "fr": "Pour votre N+1",
        "darija": "L N+1 dyalek",
    },
    "label.commit": {"en": "Commit", "fr": "Commit", "darija": "Commit"},
    "label.branch": {"en": "branch", "fr": "branche", "darija": "branche"},
    "label.files": {
        "en": "Files touched",
        "fr": "Fichiers modifiés",
        "darija": "Les fichiers li tqasou",
    },
    "no_commit": {
        "en": "No commit: no file was changed in this session.",
        "fr": "Aucun commit : aucun fichier n'a été modifié pendant cette session.",
        "darija": "Ma kayn 7ta commit: 7ta fichier ma tbeddel f had session.",
    },
    "file.A": {"en": "added", "fr": "ajouté", "darija": "tzad"},
    "file.M": {"en": "modified", "fr": "modifié", "darija": "tbeddel"},
    "file.D": {"en": "deleted", "fr": "supprimé", "darija": "tmse7"},
    "file.other": {"en": "changed", "fr": "changé", "darija": "tbeddel"},
    "more_files": {
        "en": "... and {count} more",
        "fr": "... et {count} de plus",
        "darija": "... w {count} khrin",
    },
    "failure.done": {
        "en": "Nothing was completed in this session: {reason} No commit was made and "
        "any partial changes were discarded.",
        "fr": "Rien n'a été terminé pendant cette session : {reason} Aucun commit n'a été "
        "créé et les changements partiels ont été abandonnés.",
        "darija": "Walou ma tkemmel f had session: {reason} Ma tdar 7ta commit w "
        "t-tebdilat li ma kemloch tlla7ou.",
    },
    "failure.retry": {
        "en": "The same step will be tried again in the next session.",
        "fr": "La même étape sera retentée à la prochaine session.",
        "darija": "Nefs l-marhala ghadi t3awed f session jaya.",
    },
    "next.session": {
        "en": "Next session: {when}, step {number} of {total}: {title}",
        "fr": "Prochaine session : {when}, étape {number} sur {total} : {title}",
        "darija": "Session jaya: {when}, marhala {number} men {total}: {title}",
    },
    "next.none": {
        "en": "The plan is complete: every step is done. The work is on the branch "
        "{branch}, ready for your review.",
        "fr": "Le plan est terminé : toutes les étapes sont faites. Le travail est sur la "
        "branche {branch}, prêt pour votre relecture.",
        "darija": "L-plan sala: ga3 l-marahil salaw. L-khedma kayna f la branche {branch}, "
        "katsennak tchoufha.",
    },
    "next.waiting": {
        "en": "Work is paused until you answer.",
        "fr": "Le travail est en pause jusqu'à votre réponse.",
        "darija": "L-khedma wa9fa 7tta tjaweb.",
    },
    "question.label": {
        "en": "Question for you",
        "fr": "Question pour vous",
        "darija": "Sou2al lik",
    },
    "question.howto": {
        "en": "Answer with: mouwaddaf answer \"...\"",
        "fr": "Répondez avec : mouwaddaf answer \"...\"",
        "darija": "Jaweb b: mouwaddaf answer \"...\"",
    },
    "question.none": {
        "en": "No question for you.",
        "fr": "Pas de question pour vous.",
        "darija": "Ma kayn 7ta sou2al lik.",
    },
    "question.attempts": {
        "en": "This step failed {attempts} times in a row (last problem: {reason}). "
        "How should I proceed?",
        "fr": "Cette étape a échoué {attempts} fois de suite (dernier problème : {reason}). "
        "Comment dois-je continuer ?",
        "darija": "Had l-marhala ma sed9atch {attempts} dyal l-merrat (akhir mochkil: "
        "{reason}). Kifach nkemmel?",
    },
    # ---- the forward-ready paragraph ("For your N+1"): fallback sentences
    "manager.step_done": {
        "en": "Step {number} of {total} of the task is finished: {title}.",
        "fr": "L'étape {number} sur {total} de la tâche est terminée : {title}.",
        "darija": "L-marhala {number} men {total} dyal l-khedma salat: {title}.",
    },
    "manager.progress": {
        "en": "Overall, {done} of {total} steps are now done.",
        "fr": "Au total, {done} étape(s) sur {total} sont maintenant terminées.",
        "darija": "B chkel 3am, {done} men {total} dyal l-marahil salaw daba.",
    },
    "manager.next": {
        "en": "The next step is planned for {when}.",
        "fr": "La prochaine étape est prévue pour {when}.",
        "darija": "L-marhala jaya mbermja l {when}.",
    },
    "manager.all_done": {
        "en": "The whole task is now complete and ready to be reviewed.",
        "fr": "Toute la tâche est maintenant terminée et prête à être relue.",
        "darija": "L-khedma kamla salat daba w wajda bach tetchaf.",
    },
    "manager.blocked": {
        "en": "Work on step {number} of {total} is paused: {title}.",
        "fr": "Le travail sur l'étape {number} sur {total} est en pause : {title}.",
        "darija": "L-khedma 3la l-marhala {number} men {total} wa9fa: {title}.",
    },
    "manager.blocked_why": {
        "en": "A decision is needed from the developer before it can continue.",
        "fr": "Une décision du développeur est nécessaire avant de pouvoir continuer.",
        "darija": "Khass l-developer yakhod wa7ed l-9arar 9bel ma tkemmel.",
    },
    "manager.failed": {
        "en": "This session on step {number} of {total} did not produce a result.",
        "fr": "Cette session sur l'étape {number} sur {total} n'a pas produit de résultat.",
        "darija": "Had session 3la l-marhala {number} men {total} ma 3tat 7ta natija.",
    },
    "manager.failed_retry": {
        "en": "Nothing was lost, and the same step will be tried again.",
        "fr": "Rien n'a été perdu, et la même étape sera retentée.",
        "darija": "Walou ma mcha, w nefs l-marhala ghadi t3awed.",
    },
    # ---- mock backend prose (so demos read naturally in every language)
    "mock.summary": {
        "en": "Completed step {number} of {total}: {title}. Added {new_file} and "
        "recorded the step in {log_file}.",
        "fr": "Étape {number} sur {total} terminée : {title}. Ajout de {new_file} et "
        "étape notée dans {log_file}.",
        "darija": "Kemmelt l-marhala {number} men {total}: {title}. Zedt {new_file} w "
        "sejjelt l-marhala f {log_file}.",
    },
    "mock.next": {
        "en": "Continue with the following step of the plan.",
        "fr": "Continuer avec l'étape suivante du plan.",
        "darija": "Nkemmlou b l-marhala jaya dyal l-plan.",
    },
    "mock.next_last": {
        "en": "Review the branch and merge it when you are happy with it.",
        "fr": "Relire la branche et la fusionner quand elle vous convient.",
        "darija": "Chouf la branche w dir liha merge mlli t3jbek.",
    },
    "mock.manager": {
        "en": "Step {number} of {total} is finished: {title}. The work is saved and "
        "everything is on track.",
        "fr": "L'étape {number} sur {total} est terminée : {title}. Le travail est "
        "enregistré et tout avance comme prévu.",
        "darija": "L-marhala {number} men {total} salat: {title}. L-khedma msejjla w "
        "kolchi ghadi mezyan.",
    },
    "mock.question": {
        "en": "Before I start step {number} ({title}): should I keep the current "
        "behaviour for existing users, or is it fine to change it?",
        "fr": "Avant de commencer l'étape {number} ({title}) : dois-je garder le "
        "comportement actuel pour les utilisateurs existants, ou peut-on le changer ?",
        "darija": "9bel ma nbda l-marhala {number} ({title}): wach nkhelli dakchi kif "
        "kan l les utilisateurs l-9dam, wella momkin nbeddlou?",
    },
    "mock.blocked_summary": {
        "en": "I looked at step {number} and stopped before changing anything, "
        "because I need a decision first.",
        "fr": "J'ai étudié l'étape {number} et je me suis arrêté avant de modifier quoi "
        "que ce soit, car j'ai d'abord besoin d'une décision.",
        "darija": "Cheft l-marhala {number} w w9eft 9bel ma nbeddel chi 7aja, 7it "
        "khassni 9arar ba3da.",
    },
    # ---- status line
    "status.newspaper": {
        "en": "reading the newspaper",
        "fr": "lit le journal",
        "darija": "kay9ra l-jarida",
    },
}

_WEEKDAYS = {
    "en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
    "fr": ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"),
    "darija": ("Tnin", "Tlat", "Larb3", "Lkhmis", "Jem3a", "Sebt", "L7ed"),
}

_MONTHS = {
    "en": ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
    "fr": (
        "janvier",
        "février",
        "mars",
        "avril",
        "mai",
        "juin",
        "juillet",
        "août",
        "septembre",
        "octobre",
        "novembre",
        "décembre",
    ),
    "darija": (
        "yanayer",
        "fbrayer",
        "mars",
        "abril",
        "may",
        "younyou",
        "youlyouz",
        "ghoucht",
        "chtanbir",
        "ktoubr",
        "nouwanbir",
        "dijanbir",
    ),
}


def t(key: str, language: str, **values) -> str:
    """The string for ``key`` in ``language`` (English if a language is unknown)."""
    variants = _STRINGS[key]
    template = variants.get(language, variants["en"])
    return template.format(**values) if values else template


def format_when(when: datetime, language: str) -> str:
    """``Mon 5 Jan, 14:15`` in the report language (no locale dependency)."""
    lang = language if language in _WEEKDAYS else "en"
    weekday = _WEEKDAYS[lang][when.weekday()]
    month = _MONTHS[lang][when.month - 1]
    return f"{weekday} {when.day} {month}, {when:%H:%M}"


def all_keys() -> list[str]:
    return sorted(_STRINGS)


def languages_for(key: str) -> set[str]:
    return set(_STRINGS[key])
