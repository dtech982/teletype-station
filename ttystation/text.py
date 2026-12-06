"""Turning modern text into something a 1930s Teletype can print."""

from __future__ import annotations

import html
import re
import unicodedata
from datetime import datetime

# Characters the machine lacks, mapped to something it has. Results are
# filtered against the active character set, so entries can fall back further.
SUBSTITUTIONS = {
    "\t": " ",
    " ": " ",
    "‘": "'", "’": "'", "`": "'",
    "“": '"', "”": '"',
    "–": "-", "—": "-", "−": "-", "_": "-", "~": "-", "=": "-",
    "…": "...",
    "%": " PERCENT",
    "+": " PLUS",
    "@": " AT ",
    "[": "(", "]": ")", "{": "(", "}": ")", "<": "(", ">": ")",
    "|": "/", "\\": "/",
    "°": " DEG",
    "€": " EUROS", "£": " POUNDS",
    # Used only when a variant lacks these (ITA2):
    '"': "'", "!": ".", "&": " AND ", "#": " NO.", ";": ",", "$": " DOLLARS ",
}


def sanitize(text: str, charset: frozenset[str] | set[str]) -> str:
    """Uppercase, replace or drop anything the machine cannot print."""
    text = unicodedata.normalize("NFKD", text)
    out: list[str] = []
    for ch in text:
        if unicodedata.combining(ch):
            continue  # accent marks: E with acute becomes E
        for c in ch.upper():
            if c in charset:
                out.append(c)
                continue
            sub = SUBSTITUTIONS.get(c)
            if sub:
                out.extend(s for s in sub if s in charset)
    return "".join(out)


_TAG = re.compile(r"<[^>]+>")
_SPACES = re.compile(r"\s+")


_CONTROLS = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def strip_controls(text: str) -> str:
    """Text from outside (feeds, forecasts, other stations) as plain words:
    control characters such as BELL or a bare carriage return become spaces,
    so they can neither ring the bell nor print over a line."""
    return _CONTROLS.sub(" ", text or "")


def clean_html(text: str) -> str:
    text = _TAG.sub(" ", text or "")
    text = strip_controls(html.unescape(text))
    return _SPACES.sub(" ", text).strip()


def trim(text: str, limit: int) -> str:
    """Shorten to a word boundary, adding '...' when cut."""
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:")
    return cut + "..."


TEAR = "TEAR HERE"


def tear_line(width: int) -> str:
    """'- - - - - TEAR HERE - - - - -', across the paper: where to tear a
    printout off, the same on everything the station prints."""
    dashes = "- " * width
    if width < len(TEAR) + 6:
        return dashes[:width].rstrip()
    left = dashes[:(width - len(TEAR) - 2) // 2].rstrip()
    line = f"{left} {TEAR} "
    return line + dashes[:width - len(line)].rstrip()


def stamp(dt: datetime | None = None) -> str:
    """'FRI DEC 4 2026 1:34 AM'"""
    dt = dt or datetime.now()
    hour = dt.hour % 12 or 12
    ampm = "AM" if dt.hour < 12 else "PM"
    return f"{dt:%a %b} {dt.day} {dt.year} {hour}:{dt:%M} {ampm}".upper()
