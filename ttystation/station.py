"""The visitor-facing menu loop."""

from __future__ import annotations

import logging
import sys
from contextlib import contextmanager

from . import __version__
from .programs import Category, Program
from .terminal import PrintStopped, Teletype
from .text import stamp
from .update import RestartRequested, brief, update

log = logging.getLogger(__name__)


HINT = "TYPE A LETTER, THEN CAR RET."
# Typed in full at the main menu; not shown on it.
OPERATOR_COMMANDS = ("VERSION", "UPDATE")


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
        tty.line(f"{stamp()}   SOFTWARE VERSION {__version__}")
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
            choice = self.ask("SELECTION: ")
            if choice is None:  # BREAK: start over at the top
                show_menu = True
                continue
            if not choice:  # CAR RET alone: print the menu again
                show_menu = True
                continue
            command = choice.replace(" ", "")
            if command in OPERATOR_COMMANDS:
                show_menu = self.operator(command)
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
            choice = self.ask("SELECTION: ", timeout=self.submenu_timeout)
            if not choice:  # CAR RET alone, no answer, or BREAK
                return
            program = by_key.get(choice[0])
            if program is not None:
                tty.newline()
                self.run_program(program)
                return
            tty.line(f"NOT UNDERSTOOD. TYPE {key_list(category.items)}, OR JUST CAR RET.")

    def ask(self, prompt: str, timeout: float | None = None) -> str | None:
        """A menu question. BREAK abandons it, as it would a program: None,
        and the caller goes back to the main menu."""
        try:
            return self.tty.read_line(prompt, timeout=timeout)
        except PrintStopped:
            self.tty.recover(None)
            return None

    def operator(self, command: str) -> bool:
        """VERSION or UPDATE, typed at the main menu. Returns whether to
        print the menu again. A finished update raises RestartRequested."""
        tty = self.tty
        if command == "VERSION":
            tty.line(f"TELETYPE STATION SOFTWARE, VERSION {__version__}.")
            return False
        code = str(self.config["station"].get("operator_code", "")).strip().upper()
        try:
            if code and (tty.read_line("OPERATOR CODE: ", timeout=60) or "").upper() != code:
                tty.line("NOT UNDERSTOOD.")
                return False
            tty.newline()

            def show(line: str) -> None:  # the installer's milestones, one line each
                line = brief(line)
                if line:
                    tty.start_line()
                    tty.line(line[: tty.width - 8])  # room for words the machine spells out

            def confirm(question: str) -> bool:
                answer = tty.read_line(f"{question} TYPE YES OR NO: ", timeout=120) or ""
                return answer.startswith("Y")

            def say(text: str) -> None:
                tty.start_line()
                tty.paragraph(text)

            @contextmanager
            def installing():  # BREAK must not leave an install half done
                saved, tty.stop_on_break = tty.stop_on_break, False
                try:
                    yield
                finally:
                    tty.stop_on_break = saved

            result = update(say, show, tick=lambda: tty.write("."), confirm=confirm,
                            check=tty.check_stop, installing=installing)
        except PrintStopped:
            tty.recover("--- UPDATE STOPPED. NOTHING WAS CHANGED. ---")
            return True
        if result == "updated":
            say("RESTARTING WITH THE NEW VERSION...")
            tty.ring("done")
            raise RestartRequested
        return True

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
