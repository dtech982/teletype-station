"""Your name in Baudot: each letter with the five pulses that carry it.

    D     X..X.
    I     .XX..

X is a mark (current flowing in the loop), . is a space (no current). The
pulses read left to right in the order they go down the wire.
"""

from __future__ import annotations

from ..baudot import LTRS, code_for, pulses
from ..terminal import CHAR_TIME, Teletype
from .banner import read_name
from .base import Program


def code_lines(name: str, variant: str = "us") -> list[str]:
    """One line per character of the name, plus a line for every shift code
    the machine has to send before it."""
    lines: list[str] = []
    shift = None
    for ch in name:
        code, needs = code_for(ch, variant)
        if needs is not None and needs != shift:
            label = "LTRS" if needs == LTRS else "FIGS"
            lines.append(f"  {label:<5} {pulses(needs)}   SHIFT TO {'LETTERS' if needs == LTRS else 'FIGURES'}")
            shift = needs
        label = "SPACE" if ch == " " else ch
        lines.append(f"  {label:<5} {pulses(code)}")
    return lines


class BaudotNameProgram(Program):
    key = "C"
    title = "YOUR NAME IN TELETYPE CODE"

    def run(self, tty: Teletype) -> None:
        tty.line(f"TYPE YOUR NAME, UP TO {self.settings['max_chars']} LETTERS, THEN CAR RET.")
        name = read_name(tty, self.settings)
        if name is None:
            return
        variant = self.config["printer"]["code"]
        lines = code_lines(name, variant)

        tty.newline()
        tty.tear_top()
        tty.line(f"{name} IN BAUDOT, THE 5-UNIT CODE THIS MACHINE SPEAKS")
        tty.newline()
        for line in lines:
            tty.line(line)
        tty.newline()
        tty.paragraph(
            "EACH CHARACTER TRAVELS DOWN THE WIRE AS FIVE PULSES, READ LEFT TO RIGHT. "
            "X IS A MARK: CURRENT FLOWS IN THE LOOP. . IS A SPACE: NO CURRENT. "
            "A START PULSE (SPACE) GOES BEFORE THE FIVE AND A STOP PULSE (MARK) AFTER, "
            "SO THE MACHINE KNOWS WHERE EACH CHARACTER BEGINS. "
            "FIVE PULSES ALLOW ONLY 32 CODES, SO LTRS AND FIGS SWITCH EACH CODE "
            "BETWEEN A LETTER AND A FIGURE, THE WAY A SHIFT KEY DOES."
        )
        seconds = len(lines) * CHAR_TIME
        tty.line(f"YOUR NAME TOOK {seconds:.1f} SECONDS TO SEND AT 60 WORDS PER MINUTE.")
        tty.tear(self.settings["feed_lines"])
        tty.ring("done")
