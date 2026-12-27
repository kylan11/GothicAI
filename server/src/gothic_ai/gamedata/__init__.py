"""Readers for original game data (dialog lines, ...)."""

import os
import re

_ASCII_UPPER = str.maketrans("abcdefghijklmnopqrstuvwxyz", "ABCDEFGHIJKLMNOPQRSTUVWXYZ")


def script_symbol(name: str) -> str:
    """Daedalus folds ASCII case. U+0080..U+00FF preserve the original symbol bytes in JSON."""
    return name.translate(_ASCII_UPPER)


def session_language() -> str:
    """The launcher passes the resolved game language to each server process."""
    return os.environ.get("GAME_LANG") or os.getenv("GOTHIC_DUB_LANG") or "ru"


def speech_instruction() -> str:
    tag = session_language()
    language = {"ru": "Russian", "pl": "Polish", "en": "English"}.get(tag, tag)
    return f"Write every spoken line in {language}, including dialogue returned in tool arguments."


def story_instruction() -> str:
    if session_language() != "en":
        return speech_instruction()
    return (
        "Write every name, nickname, premise, character profile, menu choice, spoken line, memory and "
        "journal entry in English, even when the brief is in Russian. Keep game IDs unchanged."
    )


def story_language_errors(text: str) -> list[str]:
    if re.search(r"</?(?:parameter|tool_call|function)(?:[=>\s]|$)", text, re.IGNORECASE):
        return ["Use one structured tool call. Remove all tool markup from the field values."]
    if session_language() == "en" and re.search(r"[\u0400-\u052f]", text):
        return ["Rewrite all Russian text in English, including names. Use Latin letters."]
    return []
