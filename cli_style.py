"""Small dependency-free ANSI styling helpers for interactive CLI output."""
from __future__ import annotations

import os
import sys
from typing import TextIO

ANSI_STYLES = {
    "red": "31",
    "green": "32",
    "yellow": "33",
    "blue": "34",
    "cyan": "36",
    "dim": "2",
}


def colorize(text: str, style: str, stream: TextIO | None = None) -> str:
    if style not in ANSI_STYLES:
        raise ValueError(f"Unknown terminal style: {style}")
    target = stream if stream is not None else sys.stdout
    if "NO_COLOR" in os.environ or os.environ.get("TERM") == "dumb":
        return text
    try:
        if not target.isatty():
            return text
    except OSError:
        return text
    return f"\x1b[{ANSI_STYLES[style]}m{text}\x1b[0m"


def cli_print(
    text: str,
    style: str | None = None,
    *,
    file: TextIO | None = None,
) -> None:
    stream = file if file is not None else sys.stdout
    print(colorize(text, style, stream) if style else text, file=stream)
