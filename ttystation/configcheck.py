"""Checks config.toml (and calibration.toml) against the known settings.

A misspelled setting is otherwise silently ignored, which is the most
confusing kind of mistake: the station runs, just not as configured.
Unknown settings are warnings; values of the wrong kind are errors.
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass

# Settings with a fixed set of values, or a sensible range.
CHOICES = {
    "device.mode": ("sim", "serial"),
    "device.protocol": ("baudot", "ascii"),
    "device.data_bits": (5, 6, 7, 8),
    "device.stop_bits": (1, 1.5, 2),
    "printer.code": ("us", "ita2"),
    "telegram.web": ("off", "code", "open", True, False),   # true and false: from 0.9.0
    "telegram.style": ("classic", "plain"),
    "tictactoe.skill": ("easy", "fair", "perfect"),
    "wolfpack.u_boats": (1, 2, 3),
    "telegram.service": ("", "DL", "NL", "LT"),
    "telegram.sheet": ("auto", "half", "full", "off"),
}
RANGES = {
    "device.baud": (10, 1200),
    "printer.width": (20, 200),
    "printer.cr_fill": (0, 10),
    "printer.sim_speed": (0, 1000),
    "web.port": (1, 65535),
    "photo.max_minutes": (1, 30),   # 30: the hard ceiling, see jobs.MAX_PRINT_MINUTES
    "photo.long_minutes": (1, 30),
    "photo.max_lines": (1, 400),
    "photo.long_lines": (1, 400),
    "weather.latitude": (-90, 90),
    "weather.longitude": (-180, 180),
}
# Values whose default is empty text but which may also be a number.
TEXT_OR_NUMBER = {"about.year"}
TEXT_OR_BOOL = {"telegram.web"}
# Whole numbers, whatever their default. Durations may have fractions.
DURATION_WORDS = ("timeout", "seconds", "minutes", "hours", "after", "speed")


@dataclass
class Problem:
    level: str   # "error" or "warning"
    where: str   # e.g. "printer.widht"
    message: str

    def __str__(self) -> str:
        return f"{self.where}: {self.message}"


def _kind(value) -> str:
    if isinstance(value, bool):
        return "true or false"
    if isinstance(value, int):
        return "a whole number"
    if isinstance(value, float):
        return "a number"
    if isinstance(value, str):
        return "text in quotes"
    if isinstance(value, list):
        return "a list [ ... ]"
    if isinstance(value, dict):
        return "a section"
    return type(value).__name__


def _fits(default, value, where: str) -> bool:
    if where in TEXT_OR_NUMBER:
        return isinstance(value, (str, int)) and not isinstance(value, bool)
    if where in TEXT_OR_BOOL:
        return isinstance(value, (str, bool))
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, int):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        whole = not any(word in where.rsplit(".", 1)[-1] for word in DURATION_WORDS)
        return isinstance(value, int) or not whole or value == int(value)
    if isinstance(default, float):
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, type(default))


def check(raw: dict, defaults: dict) -> list[Problem]:
    """Problems in a user's settings (as read from the file, before merging)."""
    problems: list[Problem] = []

    def walk(user: dict, default: dict, path: list[str]) -> None:
        for key, value in user.items():
            where = ".".join(path + [key])
            if key not in default:
                guess = difflib.get_close_matches(key, list(default), n=1, cutoff=0.6)
                hint = f" Did you mean {'.'.join(path + [guess[0]])}?" if guess else ""
                what = "section" if isinstance(value, dict) else "setting"
                problems.append(Problem("warning", where, f"not a known {what}, so it is ignored.{hint}"))
                continue
            expected = default[key]
            if isinstance(expected, dict):
                if not isinstance(value, dict):
                    problems.append(Problem("error", where, f"should be a section [{where}], not {_kind(value)}."))
                elif expected:  # an empty default section accepts anything
                    walk(value, expected, path + [key])
                continue
            if not _fits(expected, value, where):
                problems.append(Problem("error", where, f"should be {_kind(expected)}, not {_kind(value)} ({value!r})."))
                continue
            if where in CHOICES and value not in CHOICES[where]:
                options = " or ".join(repr(c) for c in CHOICES[where])
                problems.append(Problem("error", where, f"should be {options}, not {value!r}."))
            elif where in RANGES and not RANGES[where][0] <= value <= RANGES[where][1]:
                low, high = RANGES[where]
                problems.append(Problem("error", where, f"should be from {low} to {high}, not {value!r}."))

    walk(raw, defaults, [])
    for i, feed in enumerate(raw.get("news", {}).get("feeds", []) or []):
        if not (isinstance(feed, dict) and isinstance(feed.get("name"), str) and isinstance(feed.get("url"), str)):
            problems.append(Problem("error", f"news.feeds[{i + 1}]", "each wire needs name = \"...\" and url = \"...\"."))
    return problems


def report(problems: list[Problem], source: str) -> str:
    return f"{source}:\n" + "\n".join(f"  {p.level.upper()}: {p}" for p in problems)
