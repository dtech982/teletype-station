"""The visitor-facing menu loop."""

from __future__ import annotations

import logging
import sys

from .programs import Program
from .terminal import PrintStopped, Teletype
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
            self.run_program(program)

    def run_program(self, program: Program) -> None:
        """Run one menu program. A stop request, or Ctrl+C on the laptop, ends
        the program and returns to the menu; the station keeps running.
        (Ctrl+C at the menu prompt itself still quits the station.)"""
        self.tty.stop.clear()  # a stale request must not stop the next program
        try:
            program.run(self.tty)
        except PrintStopped as stop:
            self.stopped(program, stop.reason)
        except KeyboardInterrupt:
            self.stopped(program, "operator pressed Ctrl+C")
        except EOFError:
            raise
        except Exception:
            log.exception("program %s failed", program.title)
            self.tty.start_line()
            self.tty.line("SORRY, THAT PROGRAM HAD A FAULT. RETURNING TO MENU.")

    def stopped(self, program: Program, reason: str) -> None:
        log.warning("stopped %s: %s", program.title, reason)
        print(f"\n[operator] stopped {program.title}: {reason}. Back to the menu; "
              "Ctrl+C at the menu quits.", file=sys.stderr)
        self.tty.recover()
