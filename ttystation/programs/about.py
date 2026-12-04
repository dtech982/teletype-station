"""A short introduction to the machine for first-time visitors."""

from __future__ import annotations

from ..terminal import Teletype
from .base import Program

# About 60 seconds at 60 words a minute. Replace with [about] paragraphs.
PARAGRAPHS = [
    "THIS IS A TELETYPE, A PRINTING TELEGRAPH. FROM THE 1920S TO THE 1980S, "
    "MACHINES LIKE IT SENT NEWS, WEATHER REPORTS AND TELEGRAMS ACROSS THE "
    "COUNTRY BY WIRE.",
    "IT PRINTS ABOUT 6 LETTERS A SECOND. EACH LETTER TRAVELS AS 5 ON-OFF "
    "PULSES, CALLED BAUDOT CODE. THERE ARE NO SMALL LETTERS.",
    "TODAY A SMALL COMPUTER TAKES THE PLACE OF THE TELEGRAPH LINE. IT RUNS "
    "THE MENU AND ANSWERS WHAT YOU TYPE.",
]


def machine_line(model: str, year: str | int) -> str:
    """'THIS MACHINE IS A TELETYPE MODEL 15, BUILT IN 1943.' or ''."""
    if not model:
        return ""
    built = f", BUILT IN {year}" if year else ""
    return f"THIS MACHINE IS A TELETYPE {model}{built}."


class AboutProgram(Program):
    key = "A"
    title = "ABOUT THIS MACHINE"

    def run(self, tty: Teletype) -> None:
        paragraphs = list(self.settings.get("paragraphs") or PARAGRAPHS)
        extra = machine_line(str(self.settings.get("model", "")).strip(), self.settings.get("year", ""))
        if extra:
            paragraphs.insert(1, extra)
        for i, text in enumerate(paragraphs):
            if i:
                tty.newline()
            tty.paragraph(text)
