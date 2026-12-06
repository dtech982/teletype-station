"""The visitor-facing menu loop."""

from __future__ import annotations

import logging
import sys
import threading
import time
from contextlib import contextmanager

from . import __version__
from .programs import Category, Program
from .terminal import MainMenu, PrintStopped, Teletype
from .text import stamp
from .update import RestartRequested, brief, update

log = logging.getLogger(__name__)


HINT = "TYPE A LETTER, THEN CAR RET."
MENU_HINT = "TYPE MENU AT ANY QUESTION TO COME BACK TO THE MAIN MENU."
# Typed in full at the main menu; not shown on it.
OPERATOR_COMMANDS = ("VERSION", "UPDATE", "DOCTOR", "LONGPHOTO", "SETTINGS")
CODE_TRIES = 3            # wrong operator codes allowed...
CODE_WINDOW = 600         # ...in this many seconds,
CODE_LOCKOUT = 900        # before the code is refused outright for this long
DOCTOR_LABELS = {"FAIL": "PROBLEM", "WARN": "WORTH A LOOK", "INFO": "NOTE"}
DOT_SECONDS = 3  # while a slow check runs, a dot this often shows the machine is busy


def key_list(entries) -> str:
    """'A, N, T OR G'"""
    keys = [e.key for e in entries]
    return keys[0] if len(keys) == 1 else f"{', '.join(keys[:-1])} OR {keys[-1]}"


class Station:
    def __init__(self, tty: Teletype, config: dict, programs: list[Program],
                 menu: list[Program | Category] | None = None, idle=None, mail=None,
                 services: dict | None = None):
        self.tty = tty
        self.idle = idle  # idle.IdleMode: prints the wire while no one is here
        self.mail = mail  # telex.Mailroom: prints telexes from other stations
        self.services = services if services is not None else {}  # shared with the programs
        self.code_failures: list[float] = []
        self.locked_until = 0.0
        # Asked in turn whenever the menu is waiting: each may print something.
        self.lookups = [x for x in (mail, idle) if x is not None]
        self.last_input = time.monotonic()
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
        tty.line(MENU_HINT)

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
        self.tty.menu_word = True  # MENU at any question comes back here
        self.banner()
        for lookup in self.lookups:
            lookup.start()
        show_menu = True
        while True:
            if show_menu:
                self.menu()
            self.last_input = time.monotonic()  # idle time counts from each menu question
            choice = self.ask_main()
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
            choice = self.ask("SELECTION: ", timeout=self.submenu_timeout)  # MENU: None too
            if not choice:  # CAR RET alone, no answer, or BREAK
                return
            program = by_key.get(choice[0])
            if program is not None:
                tty.newline()
                self.run_program(program)
                return
            tty.line(f"NOT UNDERSTOOD. TYPE {key_list(category.items)}, OR JUST CAR RET.")

    def ask_main(self) -> str | None:
        """The main menu's question. While it waits, messages from other
        stations print, and idle mode may go on the wire; the prompt is given
        again after anything printed. None: BREAK, or a printout was stopped,
        so the menu is printed again."""
        if not self.lookups:
            return self.ask("SELECTION: ")
        from .idle import stopped_by_visitor
        prompt = "SELECTION: "
        wait = min(lookup.poll_seconds() for lookup in self.lookups)
        while True:
            try:
                answer = self.tty.read_line(prompt, timeout=wait, quiet_timeout=True)
            except MainMenu:  # MENU at the main menu: print it again
                self.visitor_came()
                return ""
            except PrintStopped:  # BREAK at the prompt
                self.tty.recover(None)
                self.visitor_came()
                return None
            if answer is not None:
                self.visitor_came()
                return answer
            printed = False
            try:
                for lookup in list(self.lookups):
                    try:
                        printed = lookup.run(self.tty, self.last_input) or printed
                    except PrintStopped:
                        raise
                    except Exception:  # one faulty look-up must not stop the station
                        log.exception("%s failed while the menu waited", type(lookup).__name__)
            except PrintStopped as stop:
                if not stopped_by_visitor(stop):
                    raise
                self.tty.recover("--- PRINTING STOPPED ---")
                self.visitor_came()
                return None
            prompt = "SELECTION: " if printed else None

    def visitor_came(self) -> None:
        for lookup in self.lookups:
            lookup.visitor_came()

    def ask(self, prompt: str, timeout: float | None = None) -> str | None:
        """A menu question. BREAK abandons it, as it would a program: None,
        and the caller goes back to the main menu."""
        try:
            return self.tty.read_line(prompt, timeout=timeout)
        except MainMenu:
            return ""
        except PrintStopped:
            self.tty.recover(None)
            return None

    def operator_code(self) -> str:
        return str(self.config["station"].get("operator_code", "")).strip().upper()

    def operator_code_ok(self, required: bool = False,
                         locked: str = "SETTINGS ARE LOCKED UNTIL AN OPERATOR CODE IS SET ON THE "
                                       "COMPUTER (STATION.OPERATOR_CODE IN CONFIG.TOML).") -> bool:
        """Ask for station.operator_code, if one is set, typed over a blot so
        it cannot be read on the paper. required: with no code set, refuse.
        After CODE_TRIES wrong codes the code is refused for a while, so it
        cannot be guessed. BREAK raises PrintStopped."""
        code = self.operator_code()
        if not code:
            if required:
                self.tty.paragraph(locked)
            return not required
        now = time.monotonic()
        if now < self.locked_until:
            self.tty.line("TOO MANY WRONG CODES. TRY AGAIN LATER.")
            return False
        answer = self.tty.read_secret("OPERATOR CODE: ", timeout=60)
        if (answer or "").upper() == code:
            self.code_failures.clear()
            return True
        self.code_failures = [t for t in self.code_failures if now - t < CODE_WINDOW] + [now]
        log.warning("wrong operator code typed at the Teletype")
        if len(self.code_failures) >= CODE_TRIES:
            self.locked_until = now + CODE_LOCKOUT
            self.code_failures.clear()
            self.tty.line("TOO MANY WRONG CODES. TRY AGAIN LATER.")
        else:
            self.tty.line("NOT UNDERSTOOD.")
        return False

    # Changing what the station offers while it runs (from SETTINGS)

    def add_lookup(self, lookup) -> None:
        lookup.start()
        self.lookups.insert(0, lookup)

    def remove_lookup(self, lookup) -> None:
        lookup.stop()
        if lookup in self.lookups:
            self.lookups.remove(lookup)

    def set_program(self, name: str, on: bool) -> None:
        """Switch a program on or off, and arrange the menu again."""
        from .programs import REGISTRY, build_menu
        names = self.config["station"]["programs"]
        current = [p for p in self.programs if getattr(p, "name", "") != name]
        if on:
            program = REGISTRY[name](self.config.get(name, {}), self.config, self.services)
            program.name = name
            current.append(program)
            if name not in names:
                names.append(name)
        elif name in names:
            names.remove(name)
        self.programs = current
        self.entries = build_menu(self.config, self.programs)
        self.by_key = {e.key: e for e in self.entries}

    def operator(self, command: str, code_given: bool = False) -> bool:
        """An operator command typed at the main menu. Returns whether to
        print the menu again. A finished update raises RestartRequested."""
        tty = self.tty
        if command == "VERSION":
            tty.line(f"TELETYPE STATION SOFTWARE, VERSION {__version__}.")
            return False
        if command == "DOCTOR":
            self.doctor()
            return True
        if command == "LONGPHOTO":
            return self.long_photo()
        if command == "SETTINGS":
            return self.settings()
        try:
            tty.newline()

            def show(line: str) -> None:  # the installer's milestones, one line each
                line = brief(line)
                if line:
                    tty.start_line()
                    tty.line(line[: tty.width - 8])  # room for words the machine spells out

            def confirm(question: str) -> bool:
                """Anyone may ask whether there is a new version; installing it
                (the station is out of use meanwhile) takes the operator code."""
                answer = tty.read_line(f"{question} TYPE YES OR NO: ", timeout=120) or ""
                if not answer.startswith("Y"):
                    return False
                return code_given or self.operator_code_ok(
                    required=True, locked="INSTALLING AN UPDATE FROM THE TELETYPE NEEDS AN "
                                          "OPERATOR CODE, SET ON THE COMPUTER "
                                          "(STATION.OPERATOR_CODE IN CONFIG.TOML).")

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
        except MainMenu:
            return True
        except PrintStopped:
            tty.recover("--- UPDATE STOPPED. NOTHING WAS CHANGED. ---")
            return True
        if result == "updated":
            say("RESTARTING WITH THE NEW VERSION...")
            tty.ring("done")
            raise RestartRequested
        return True

    def settings(self) -> bool:
        """SETTINGS: the operator's settings, behind the operator code."""
        from .settings import SettingsMenu
        try:
            if not self.operator_code_ok(required=True):
                return False
            SettingsMenu(self).run()
        except MainMenu:
            self.tty.line("LEFT SETTINGS.")
        except PrintStopped:
            self.tty.recover("--- LEFT SETTINGS ---")
        return True

    def update_software(self) -> bool:
        """UPDATE, once the operator code has been given."""
        return self.operator("UPDATE", code_given=True)

    def long_photo(self) -> bool:
        """LONGPHOTO: one photo code that allows a long print (photo.long_minutes,
        at most 30). A secret menu item: not listed, but open to whoever knows
        it, with no code; the operator can always stop a print."""
        photo = next((p for p in self.programs if getattr(p, "name", "") == "photo"), None)
        if photo is None:
            self.tty.line("PHOTO PRINTING IS NOT SWITCHED ON AT THIS STATION.")
            return False
        self.tty.newline()
        self.run_program(photo, long=True)
        return True

    def doctor(self) -> None:
        """The same checks as `ttystation doctor`, on paper: only what needs
        attention is printed, and a count of the rest. Reads, changes nothing."""
        from .doctor import FAIL, OK, WARN, sections
        tty = self.tty
        path = (self.config.get("runtime") or {}).get("config_path")
        found = []
        try:
            tty.start_line()
            tty.newline()
            tty.write("STATION CHECK:")
            for i, (title, run) in enumerate(sections(self.config, path, in_station=True)):
                tty.write(f"{',' if i else ''} {title.upper()}")
                found += self._while_busy(title, run)
            tty.write(".")
            tty.newline()
            for r in found:
                if r.status == OK:
                    continue
                tty.paragraph(f"{DOCTOR_LABELS.get(r.status, r.status)}: {r.what.rstrip('.')}.",
                              subsequent_indent="  ")
                if r.fix:
                    fix = r.fix if r.status == "INFO" else f"TO FIX: {r.fix}"
                    tty.paragraph(fix, indent="  ", subsequent_indent="  ")
            failures = sum(r.status == FAIL for r in found)
            warnings = sum(r.status == WARN for r in found)
            tty.line(f"{sum(r.status == OK for r in found)} CHECKS PASSED.")
            if failures:
                tty.line(f"{failures} PROBLEM(S) NEED FIXING.")
            elif warnings:
                tty.line(f"WORKING, WITH {warnings} THING(S) WORTH A LOOK.")
            else:
                tty.line("EVERYTHING LOOKS GOOD.")
            if failures or warnings:
                tty.ring("attention")
        except PrintStopped:
            tty.recover("--- CHECK STOPPED ---")

    def _while_busy(self, title: str, run) -> list:
        """Run one group of checks in the background; meanwhile print a dot
        now and then, and let BREAK stop the wait."""
        from .doctor import WARN, Result
        box: list = []

        def work():
            try:
                box.extend(run())
            except Exception as exc:  # a check that breaks is itself worth reporting
                log.exception("station check %s failed", title)
                box.append(Result(WARN, f"The {title.lower()} check did not finish ({exc})"))

        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        last = time.monotonic()
        while worker.is_alive():
            worker.join(0.25)
            self.tty.check_stop()
            if worker.is_alive() and time.monotonic() - last >= DOT_SECONDS:
                self.tty.write(".")
                last = time.monotonic()
        return list(box)

    def run_program(self, program: Program, long: bool = False) -> None:
        """Run one menu program. A stop request, or Ctrl+C on the laptop, ends
        the program and returns to the menu; the station keeps running.
        (Ctrl+C at the menu prompt itself still quits the station.)
        long: the photo program with an operator's long-print limits."""
        self.tty.stop.clear()  # a stale request must not stop the next program
        try:
            if long:
                program.run(self.tty, long=True)
            else:
                program.run(self.tty)
        except MainMenu:  # MENU typed at one of the program's questions
            self.tty.start_line()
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
