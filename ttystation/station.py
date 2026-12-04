"""The visitor-facing menu loop."""

from __future__ import annotations

import logging
import sys

from .programs import Category, Program
from .terminal import PrintStopped, Teletype
from .text import stamp

log = logging.getLogger(__name__)


HINT = "TYPE A LETTER, THEN CAR RET."


def key_list(entries) -> str:
    """'A, N, T OR G'"""
    keys = [e.key for e in entries]
    return keys[0] if len(keys) == 1 else f"{', '.join(keys[:-1])} OR {keys[-1]}"


class Station:
    def __init__(self, tty: Teletype, config: dict, programs: list[Program],
                 menu: list[Program | Category] | None = None):
        self.tty = tty
        self.config = config
        self.programs = programs
        self.entries = programs if menu is None else menu
        self.by_key = {e.key: e for e in self.entries}
        self.submenu_timeout = config["station"].get("submenu_timeout", 120) or None

    def banner(self) -> None:
        tty = self.tty
        tty.start_line()
        tty.rule()
        tty.line(self.config["station"]["name"])
        tty.line(stamp())
        tty.rule()

    def menu(self, entries=None, heading: str | None = None, hint: str = HINT) -> None:
        tty = self.tty
        tty.start_line()
        tty.newline()
        if heading:
            tty.line(heading)
        for e in self.entries if entries is None else entries:
            tty.line(f"  {e.key}  {e.title}")
        tty.line(hint)

    def run(self) -> None:
        self.banner()
        show_menu = True
        while True:
            if show_menu:
                self.menu()
            choice = self.tty.read_line("SELECTION: ")
            if not choice:  # CAR RET alone: print the menu again
                show_menu = True
                continue
            entry = self.by_key.get(choice[0])
            if entry is None:
                # Cheaper than reprinting the whole menu
                self.tty.line(f"NOT UNDERSTOOD. TYPE {key_list(self.entries)}.")
                show_menu = False
                continue
            show_menu = True
            if isinstance(entry, Category):
                self.submenu(entry)
            else:
                self.tty.newline()
                self.run_program(entry)

    def submenu(self, category: Category) -> None:
        """Show a category's programs and run the one chosen. CAR RET alone,
        or no answer for submenu_timeout seconds, goes back to the main menu."""
        tty = self.tty
        by_key = {p.key: p for p in category.items}
        self.menu(category.items, heading=category.title,
                  hint="TYPE A LETTER, OR JUST CAR RET. FOR THE MAIN MENU.")
        while True:
            choice = tty.read_line("SELECTION: ", timeout=self.submenu_timeout)
            if not choice:
                return
            program = by_key.get(choice[0])
            if program is not None:
                tty.newline()
                self.run_program(program)
                return
            tty.line(f"NOT UNDERSTOOD. TYPE {key_list(category.items)}, OR JUST CAR RET.")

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
