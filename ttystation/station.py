"""The visitor-facing menu loop."""

from __future__ import annotations

import logging

from .programs import Program
from .terminal import Teletype
from .text import stamp

log = logging.getLogger(__name__)


class Station:
    def __init__(self, tty: Teletype, config: dict, programs: list[Program]):
        self.tty = tty
        self.config = config
        self.programs = programs
        self.by_key = {p.key: p for p in programs}

    def banner(self) -> None:
        tty = self.tty
        tty.start_line()
        tty.rule()
        tty.line(self.config["station"]["name"])
        tty.line(stamp())
        tty.rule()

    def menu(self) -> None:
        tty = self.tty
        tty.start_line()
        tty.newline()
        for p in self.programs:
            tty.line(f"  {p.key}  {p.title}")
        tty.line("TYPE A LETTER, THEN CAR RET.")

    def run(self) -> None:
        self.banner()
        while True:
            self.menu()
            choice = self.tty.read_line("SELECTION: ")
            if not choice:
                continue
            program = self.by_key.get(choice[0])
            if program is None:
                self.tty.line("NOT UNDERSTOOD. PLEASE TRY AGAIN.")
                continue
            self.tty.newline()
            try:
                program.run(self.tty)
            except (KeyboardInterrupt, EOFError):
                raise
            except Exception:
                log.exception("program %s failed", program.title)
                self.tty.start_line()
                self.tty.line("SORRY, THAT PROGRAM HAD A FAULT. RETURNING TO MENU.")
