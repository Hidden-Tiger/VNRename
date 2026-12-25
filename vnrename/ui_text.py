"""Wording and text clean-up shared by the terminal and graphical interfaces."""

import unicodedata

LENGTHS = {1: "Very short", 2: "Short", 3: "Medium", 4: "Long", 5: "Very long"}


def clean(text: object) -> str:
    """Hide control characters, so a name can't disturb what is on screen."""
    return "".join("\ufffd" if unicodedata.category(c) in ("Cc", "Cs") else c for c in str(text))


def count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"
