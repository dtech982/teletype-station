"""The rest of SETTINGS at the Teletype: every setting in config.toml, the
menu and its programs, the weather place, the news wires, the machine (port,
calibration, line tests), the log, and restarting the station.

Each setting has a rule (SPEC): what kind of value it takes and its limits,
so nothing typed at the Teletype can set a value the station cannot use.
Some settings are deliberately not changed here:

- station.operator_code: set on the computer only; never printed.
- file locations (log_dir, cache_dir, calibration_file, directory_file): so
  the Teletype cannot be used to make the station write files elsewhere.
- secret keys (relay.token, relay.station_key, telex.key): never printed. The
  relay token holds small letters, which a Teletype keyboard cannot type; it
  can be cleared. The station key and id are made by the station itself.

Machine settings (port, speed, codes) are tried before they are kept: see
trial.py.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .baudot import FIGS, LTRS, code_for
from .calibration import Calibration, calibration_path, table_for
from .exchange import clean_text
from .settings import quiet_hours_text
from .update import RestartRequested

log = logging.getLogger(__name__)

TIMEOUT = 120


@dataclass(frozen=True)
class Spec:
    kind: str                     # bool int float choice text url time hours list secret fixed special
    low: float = 0
    high: float = 0
    choices: tuple = ()           # (label, value) pairs
    length: int = 40              # longest text
    why: str = ""                 # fixed/special: why, or where to go instead
    machine: bool = False         # tried before kept (trial.py)
    live: bool = False            # takes effect at once; otherwise after a restart


def secs(low=1, high=3600, live=True):
    return Spec("int", low, high, live=live)


FILES = "THE FILE LOCATIONS ARE CHANGED ON THE COMPUTER ONLY."
SPECIAL_TELEX = "SEE TELEX IN SETTINGS."

SPEC: dict[tuple[str, str], Spec] = {
    ("device", "mode"): Spec("choice", choices=(("SERIAL PORT", "serial"), ("SIMULATOR", "sim")),
                             machine=True),
    ("device", "port"): Spec("special", why="SEE MACHINE IN SETTINGS: PORT.", machine=True),
    ("device", "baud"): Spec("choice", choices=(("60 WPM (45.45 BAUD)", 45.45), ("66 WPM (50 BAUD)", 50.0),
                                                ("75 WPM (56.88 BAUD)", 56.88), ("100 WPM (74.2 BAUD)", 74.2)),
                             machine=True),
    ("device", "data_bits"): Spec("choice", choices=(("5", 5), ("7", 7), ("8", 8)), machine=True),
    ("device", "stop_bits"): Spec("choice", choices=(("1", 1), ("1.5", 1.5), ("2", 2)), machine=True),
    ("device", "protocol"): Spec("choice", choices=(("BAUDOT", "baudot"), ("ASCII", "ascii")), machine=True),
    ("device", "echo_input"): Spec("bool", machine=True),
    ("device", "stop_on_break"): Spec("bool", machine=True),
    ("printer", "width"): Spec("int", 20, 132),
    ("printer", "code"): Spec("choice", choices=(("US", "us"), ("INTERNATIONAL (ITA2)", "ita2")), machine=True),
    ("printer", "cr_fill"): Spec("int", 0, 6, machine=True),
    ("printer", "unshift_on_space"): Spec("bool", machine=True),
    ("printer", "sim_speed"): Spec("float", 0.1, 100),
    ("printer", "tear_lines"): Spec("bool"),
    ("printer", "tear_feed"): Spec("int", 0, 20),
    ("station", "name"): Spec("text", length=40, live=True),
    ("station", "answerback"): Spec("text", length=20, live=True),
    ("station", "operator_code"): Spec("secret", why="SET ON THE COMPUTER ONLY."),
    ("station", "programs"): Spec("special", why="SEE PROGRAMS AND MENU IN SETTINGS."),
    ("station", "menu"): Spec("special", why="SEE PROGRAMS AND MENU IN SETTINGS."),
    ("station", "submenu_timeout"): secs(10),
    ("station", "calibration_file"): Spec("fixed", why=FILES),
    ("station", "log_dir"): Spec("fixed", why=FILES),
    ("station", "cache_dir"): Spec("fixed", why=FILES),
    ("bell", "enabled"): Spec("bool", live=True),
    ("bell", "long_seconds"): secs(0),
    ("news", "stories"): Spec("int", 1, 20, live=True),
    ("news", "max_summary_chars"): Spec("int", 50, 2000, live=True),
    ("news", "timeout"): secs(2, 60),
    ("news", "saved_hours"): Spec("int", 0, 168, live=True),
    ("news", "idle_timeout"): secs(30),
    ("news", "user_agent"): Spec("text", length=100, live=True),
    ("news", "feeds"): Spec("special", why="SEE NEWS WIRES IN SETTINGS."),
    ("idle", "enabled"): Spec("bool"),
    ("idle", "after_minutes"): Spec("int", 1, 240),
    ("idle", "check_minutes"): Spec("int", 1, 120),
    ("idle", "wires"): Spec("special", why="SEE NEWS WIRES IN SETTINGS."),
    ("idle", "max_stories_per_hour"): Spec("int", 0, 60),
    ("idle", "bulletins"): Spec("bool"),
    ("idle", "time_check"): Spec("bool"),
    ("idle", "line_test"): Spec("time"),
    ("idle", "quiet_hours"): Spec("hours"),
    ("telex", "url"): Spec("url"),
    ("telex", "poll_seconds"): secs(30, 3600, live=False),
    ("telex", "key"): Spec("secret", why="MADE WHEN THE STATION JOINS; NEVER PRINTED."),
    ("telex", "directory_file"): Spec("fixed", why=FILES),
    ("telex", "received_file"): Spec("fixed", why=FILES),
    ("telex", "keep"): Spec("int", 0, 200, live=True),
    ("telex", "keep_days"): Spec("int", 1, 365, live=True),
    ("weather", "place"): Spec("special", why="SEE WEATHER PLACE IN SETTINGS."),
    ("weather", "latitude"): Spec("float", -90, 90, live=True),
    ("weather", "longitude"): Spec("float", -180, 180, live=True),
    ("weather", "periods"): Spec("int", 1, 14, live=True),
    ("weather", "ask_other"): Spec("bool", live=True),
    ("weather", "other_periods"): Spec("int", 1, 14, live=True),
    ("weather", "idle_timeout"): secs(30),
    ("weather", "timeout"): secs(2, 60),
    ("weather", "user_agent"): Spec("text", length=100, live=True),
    ("about", "model"): Spec("text", length=30, live=True),
    ("about", "year"): Spec("text", length=4, live=True),
    ("about", "paragraphs"): Spec("list", length=500, live=True),
    ("telegram", "style"): Spec("choice", choices=(("CLASSIC TELEGRAM BLANK", "classic"),
                                                   ("PLAIN, QUICKER", "plain")), live=True),
    ("telegram", "service"): Spec("choice", choices=(("FULL RATE", ""), ("DAY LETTER (DL)", "DL"),
                                                     ("NIGHT LETTER (NL)", "NL"),
                                                     ("LETTER TELEGRAM (LT)", "LT")), live=True),
    ("telegram", "max_words"): Spec("int", 0, 500, live=True),
    ("telegram", "sheet"): Spec("choice", choices=(("HALF A SHEET, OR A FULL ONE IF LONGER", "auto"),
                                                   ("HALF A SHEET", "half"), ("A FULL SHEET", "full"),
                                                   ("NO TEAR LINES", "off")), live=True),
    ("telegram", "sheet_lines"): Spec("int", 20, 200, live=True),
    ("telegram", "share"): Spec("bool", live=True),
    ("telegram", "web"): Spec("special", why="SEE TELEX IN SETTINGS, THEN G."),
    ("telegram", "filter"): Spec("special", why="SEE TELEX IN SETTINGS, THEN G."),
    ("telegram", "filter_words"): Spec("special", why="SEE TELEX IN SETTINGS, THEN G."),
    ("telegram", "hold"): Spec("special", why="SEE TELEX IN SETTINGS, THEN G."),
    ("hangman", "max_misses"): Spec("int", 1, 15, live=True),
    ("hangman", "words"): Spec("list", length=20, live=True),
    ("hangman", "online"): Spec("bool", live=True),
    ("hangman", "online_timeout"): Spec("int", 1, 15, live=True),
    ("hangman", "themes"): Spec("list", length=24, live=True),
    ("hangman", "show_theme"): Spec("bool", live=True),
    ("guess", "low"): Spec("int", -100000, 100000, live=True),
    ("guess", "high"): Spec("int", -100000, 100000, live=True),
    ("tictactoe", "skill"): Spec("choice", choices=(("EASY", "easy"), ("FAIR: A FEW MISTAKES", "fair"),
                                                    ("PERFECT: NEVER LOSES", "perfect")), live=True),
    ("tictactoe", "certificate"): Spec("bool", live=True),
    ("tictactoe", "feed_lines"): Spec("int", 0, 20, live=True),
    ("ticker", "feed_lines"): Spec("int", 0, 20, live=True),
    ("wolfpack", "u_boats"): Spec("choice", choices=(("1: EASIER", 1), ("2", 2),
                                                     ("3: A WHOLE WOLFPACK", 3)), live=True),
    ("wolfpack", "turns"): Spec("int", 0, 40, live=True),
    ("wolfpack", "report"): Spec("bool", live=True),
    ("wolfpack", "roll"): Spec("bool", live=True),
    ("wolfpack", "feed_lines"): Spec("int", 0, 20, live=True),
    ("headline", "paper"): Spec("text", length=40, live=True),
    ("headline", "max_chars"): Spec("int", 4, 30, live=True),
    ("headline", "feed_lines"): Spec("int", 0, 20, live=True),
    ("headline", "briefs"): Spec("int", 0, 6, live=True),
    ("headline", "only_mine"): Spec("bool", live=True),
    ("headline", "brief_headlines"): Spec("list", length=40, live=True),
    ("headline", "stories"): Spec("special", why="STORIES ARE WRITTEN IN CONFIG.TOML ON THE COMPUTER."),
    ("banner", "max_chars"): Spec("int", 1, 40, live=True),
    ("baudot", "max_chars"): Spec("int", 1, 40, live=True),
    ("photo", "wait_minutes"): Spec("int", 1, 60, live=True),
    ("photo", "max_lines"): Spec("int", 10, 400, live=True),
    ("photo", "max_minutes"): Spec("int", 1, 30, live=True),
    ("photo", "long_minutes"): Spec("int", 1, 30, live=True),
    ("photo", "long_lines"): Spec("int", 10, 400, live=True),
    ("photo", "wifi_name"): Spec("text", length=32, live=True),
    ("relay", "enabled"): Spec("bool"),
    ("relay", "url"): Spec("url"),
    ("relay", "token"): Spec("secret", why="NEVER PRINTED. FOR THE RELAY'S OWNER ONLY; WITHOUT IT THE "
                                           "STATION USES ITS OWN KEY. IT HAS SMALL LETTERS, WHICH A "
                                           "TELETYPE CANNOT TYPE: SET IT ON THE COMPUTER. IT CAN BE "
                                           "CLEARED HERE."),
    ("relay", "station_id"): Spec("fixed", why="MADE BY THE STATION WHEN IT SIGNS UP WITH THE RELAY."),
    ("relay", "station_key"): Spec("secret", why="NEVER PRINTED. MADE BY THE STATION WHEN IT SIGNS UP "
                                                 "WITH THE RELAY."),
    ("relay", "lan_fallback"): Spec("bool"),
    ("relay", "check_seconds"): secs(1, 30, live=False),
    ("relay", "poll_seconds"): Spec("float", 0.5, 30),
    ("relay", "offline_after"): secs(5, 300, live=False),
    ("web", "enabled"): Spec("bool"),
    ("web", "host"): Spec("choice", choices=(("THIS COMPUTER ONLY", "127.0.0.1"),
                                             ("PHONES ON THE LOCAL NETWORK TOO", "0.0.0.0"))),
    ("web", "port"): Spec("int", 1024, 65535),
    ("web", "public_url"): Spec("url"),
}
LIVE_SECTIONS = {"bell", "about", "telegram", "hangman", "guess", "tictactoe", "ticker", "headline", "wolfpack",
                 "banner", "baudot", "photo"}
# The [telex] settings with their own screens in TELEX SETTINGS.
TELEX_SCREENS = {"enabled", "number", "answerback", "name", "place", "listed", "accept",
                 "approved", "block", "quiet_hours"}


def spec_for(section: str, key: str, value) -> Spec:
    if (section, key) in SPEC:
        return SPEC[(section, key)]
    if section == "telex" and key in TELEX_SCREENS:
        return Spec("special", why=SPECIAL_TELEX)
    live = section in LIVE_SECTIONS
    if isinstance(value, bool):
        return Spec("bool", live=live)
    if isinstance(value, int):
        if key.endswith("timeout"):
            return secs(10, 3600, live)
        if key == "feed_lines":
            return Spec("int", 0, 30, live=live)
        return Spec("int", 0, 10 if section == "bell" else 100000, live=live)
    if isinstance(value, float):
        return Spec("float", 0, 100000, live=live)
    if isinstance(value, list):
        return Spec("list", live=live)
    return Spec("text", live=live)


@lru_cache(maxsize=1)
def help_texts() -> dict[tuple[str, str], str]:
    """The comment beside each setting in config.example.toml."""
    from .config import EXAMPLE
    texts: dict[tuple[str, str], str] = {}
    section, last = "", None
    try:
        lines = Path(EXAMPLE).read_text().splitlines()
    except OSError:
        return texts
    for line in lines:
        header = re.match(r"^\[([a-z_.]+)\]", line)
        if header:
            section, last = header.group(1), None
            continue
        if line.startswith("[["):
            section, last = "", None
            continue
        found = re.match(r'^([a-z_]+)\s*=\s*(?:"[^"]*"|\[[^\]]*\]|[^#])*#\s*(.*)$', line)
        if found and section:
            last = (section, found.group(1))
            texts[last] = found.group(2).strip()
        elif last and re.match(r"^\s{8,}#\s*(.*)$", line):  # a comment carried on to the next line
            texts[last] += " " + line.strip().lstrip("#").strip()
        elif not line.strip().startswith("#"):
            last = None
    return texts


def show_value(spec: Spec, value) -> str:
    if spec.kind == "secret":
        return "SET" if value else "NOT SET"
    if spec.kind == "bool":
        return "YES" if value else "NO"
    if spec.kind == "choice":
        return next((label for label, v in spec.choices if v == value), str(value).upper())
    if isinstance(value, list):
        return f"{len(value)} ITEM{'S' if len(value) != 1 else ''}"
    if value == "" or value is None:
        return "NONE"
    return str(value).upper()


class Screens:
    """Shared by the settings screens: asking, saving, restarting."""

    def __init__(self, menu):
        self.menu = menu
        self.station = menu.station
        self.tty = menu.tty
        self.config = menu.config

    def ask(self, prompt: str) -> str | None:
        return self.tty.read_line(prompt, timeout=TIMEOUT)

    def yes(self, question: str) -> bool:
        return (self.ask(f"{question} TYPE YES OR NO: ") or "").startswith("Y")

    def restart_now(self, why: str = "") -> None:
        if why:
            self.tty.paragraph(why)
        if self.yes("RESTART THE STATION NOW?"):
            self.restart()
        else:
            self.tty.line("IT WILL TAKE EFFECT AT THE NEXT RESTART.")

    def restart(self) -> None:
        self.tty.line("RESTARTING...")
        raise RestartRequested

    def machine_change(self, updates: dict) -> None:
        """Machine settings: tried, then kept only if OK is typed after the restart."""
        from . import trial
        if not (self.config.get("runtime") or {}).get("config_path"):
            self.tty.paragraph("THIS STATION HAS NO SETTINGS FILE: RUN SETUP ON THE COMPUTER.")
            return
        self.tty.paragraph("THE STATION WILL RESTART WITH THE NEW SETTINGS AND ASK FOR OK. IF THE "
                           "TELETYPE CANNOT ANSWER, THE PREVIOUS SETTINGS COME BACK BY THEMSELVES "
                           "WITHIN A MINUTE.")
        if not self.yes("GO AHEAD?"):
            self.tty.line("NOTHING CHANGED.")
            return
        trial.begin(self.config)
        self.menu.save(updates)
        self.restart()


# ── Every setting ────────────────────────────────────────────────────────────

class AllSettings(Screens):
    SECTIONS = ("device", "printer", "station", "bell", "news", "idle", "telex", "weather", "about",
                "telegram", "hangman", "guess", "tictactoe", "ticker", "headline", "wolfpack", "banner",
                "baudot",
                "photo", "relay", "web")

    def run(self) -> None:
        tty = self.tty
        while True:
            tty.newline()
            tty.line("ALL SETTINGS. SECTIONS:")
            names = [s.upper() for s in self.SECTIONS]
            for i in range(0, len(names), 6):
                tty.line("  " + "  ".join(names[i:i + 6]))
            answer = (self.ask("SECTION, OR CAR RET TO GO BACK: ") or "").replace(" ", "").lower()
            if not answer:
                return
            if answer not in self.SECTIONS:
                tty.line("NO SUCH SECTION.")
                continue
            self.section(answer)

    def section(self, section: str) -> None:
        tty = self.tty
        while True:
            values = self.config[section]
            keys = list(values)
            tty.newline()
            tty.line(section.upper())
            for n, key in enumerate(keys, 1):
                spec = spec_for(section, key, values[key])
                tty.line(f"{n:>3}  {key.upper()} = {show_value(spec, values[key])}"[: tty.width])
            answer = self.ask("NUMBER TO CHANGE, OR CAR RET: ")
            if not answer:
                return
            if not answer.isdigit() or not 1 <= int(answer) <= len(keys):
                tty.line("NOT UNDERSTOOD.")
                continue
            self.change(section, keys[int(answer) - 1])

    def change(self, section: str, key: str) -> None:
        tty = self.tty
        value = self.config[section][key]
        spec = spec_for(section, key, value)
        tty.newline()
        tty.line(f"{section.upper()} {key.upper()} = {show_value(spec, value)}")
        about = help_texts().get((section, key))
        if about:
            tty.paragraph(about, indent="  ", subsequent_indent="  ")
        if spec.kind in ("fixed", "special"):
            tty.line(spec.why)
            return
        if spec.kind == "secret":
            tty.paragraph(spec.why)
            if (section, key) == ("relay", "token") and value and \
                    self.yes("CLEAR IT (THE STATION THEN USES ITS OWN KEY WITH THE RELAY)?"):
                self.apply(section, key, spec, "")
            return
        if spec.kind == "list":
            ListEditor(self, section, key, spec).run()
            return
        new = self.ask_value(spec, value)
        if new is None or new == value:
            tty.line("NOTHING CHANGED.")
            return
        if (section, key) in (("guess", "low"), ("guess", "high")):
            low = new if key == "low" else self.config["guess"]["low"]
            high = new if key == "high" else self.config["guess"]["high"]
            if low >= high:
                tty.line("THE LOW NUMBER MUST BE BELOW THE HIGH ONE. NOTHING CHANGED.")
                return
        self.apply(section, key, spec, new)

    def ask_value(self, spec: Spec, value):
        """A new value that obeys the rule, or None to keep the old one."""
        tty = self.tty
        if spec.kind == "bool":
            answer = (self.ask("NEW VALUE, YES OR NO (CAR RET KEEPS IT): ") or "")[:1]
            return {"Y": True, "N": False}.get(answer)
        if spec.kind == "choice":
            for n, (label, _) in enumerate(spec.choices, 1):
                tty.line(f"  {n}  {label}")
            answer = self.ask("CHOICE (CAR RET KEEPS IT): ") or ""
            if answer.isdigit() and 1 <= int(answer) <= len(spec.choices):
                return spec.choices[int(answer) - 1][1]
            return None
        for _ in range(3):
            if spec.kind in ("int", "float"):
                prompt = f"NEW VALUE, {fmt(spec.low)} TO {fmt(spec.high)} (CAR RET KEEPS IT): "
            elif spec.kind == "time":
                prompt = "NEW TIME, LIKE 09:00, OR NONE (CAR RET KEEPS IT): "
            elif spec.kind == "hours":
                prompt = "NEW HOURS, LIKE 22:00-07:00, OR NONE (CAR RET KEEPS IT): "
            elif spec.kind == "url":
                prompt = "NEW ADDRESS, LIKE HTTPS://EXAMPLE.ORG, OR NONE (CAR RET KEEPS IT): "
            else:
                prompt = f"NEW TEXT, UP TO {spec.length} (NONE FOR EMPTY, CAR RET KEEPS IT): "
            answer = self.ask(prompt)
            if not answer:
                return None
            new = parse_value(spec, answer)
            if new is not None:
                return new
            tty.line("NOT ALLOWED HERE. TRY AGAIN, OR CAR RET.")
        return None

    def apply(self, section: str, key: str, spec: Spec, new) -> None:
        updates = {(section, key): new}
        if spec.machine:
            self.machine_change(updates)
            return
        self.menu.save(updates)
        if (section, key) == ("station", "answerback"):
            self.tty.answerback = new or self.tty.answerback
        if (section, key) == ("station", "submenu_timeout"):
            self.station.submenu_timeout = new
        if spec.live:
            self.tty.line("SAVED. IT TAKES EFFECT AT ONCE.")
        else:
            self.tty.line("SAVED.")
            self.restart_now("THIS TAKES EFFECT WHEN THE STATION RESTARTS.")


def fmt(number: float) -> str:
    return str(int(number)) if float(number).is_integer() else str(number)


URL = re.compile(r"^https?://[a-z0-9.-]+(:\d{1,5})?(/[a-z0-9._~:/?#@!$&'()*+,;=%-]*)?$")


def parse_value(spec: Spec, text: str):
    """Typed text as a value that obeys spec, or None."""
    text = text.strip()
    if spec.kind == "int":
        if re.fullmatch(r"-?\d{1,7}", text) and spec.low <= int(text) <= spec.high:
            return int(text)
        return None
    if spec.kind == "float":
        if re.fullmatch(r"-?\d{1,7}(\.\d{1,6})?", text) and spec.low <= float(text) <= spec.high:
            return float(text)
        return None
    if spec.kind == "time":
        if text.upper() in ("NONE", "OFF", "NO"):
            return ""
        found = re.fullmatch(r"(\d{1,2}):?(\d{2})", text)
        if found and int(found[1]) < 24 and int(found[2]) < 60:
            return f"{int(found[1]):02d}:{found[2]}"
        return None
    if spec.kind == "hours":
        return quiet_hours_text(text)
    if spec.kind == "url":
        if text.upper() in ("NONE", "OFF"):
            return ""
        url = text.lower()  # a Teletype types capitals; web addresses are written small
        return url if URL.match(url) else None
    if spec.kind == "text":
        if text.upper() == "NONE":
            return ""
        return clean_text(text, spec.length) or None
    return None


class ListEditor(Screens):
    def __init__(self, parent: Screens, section: str, key: str, spec: Spec):
        super().__init__(parent.menu)
        self.parent, self.section, self.key, self.spec = parent, section, key, spec

    def run(self) -> None:
        tty = self.tty
        while True:
            items = list(self.config[self.section][self.key])
            tty.newline()
            tty.line(f"{self.section.upper()} {self.key.upper()}: {len(items)}")
            for n, item in enumerate(items, 1):
                tty.paragraph(f"{n:>3}  {item}", subsequent_indent="     ")
            answer = (self.ask("A ADD  R REMOVE, OR CAR RET: ") or "")[:1]
            if not answer:
                return
            if answer == "A":
                text = self.ask("NEW ITEM: ")
                item = clean_text(text, self.spec.length) if text else ""
                if self.key == "words":
                    item = re.sub(r"[^A-Z]", "", item)
                if not item:
                    tty.line("NOTHING ADDED.")
                    continue
                if len(items) >= 500:
                    tty.line("THE LIST IS FULL.")
                    continue
                items.append(item)
            elif answer == "R":
                which = self.ask("NUMBER TO REMOVE: ") or ""
                if not which.isdigit() or not 1 <= int(which) <= len(items):
                    tty.line("NOT UNDERSTOOD.")
                    continue
                items.pop(int(which) - 1)
            else:
                tty.line("NOT UNDERSTOOD.")
                continue
            self.parent.apply(self.section, self.key, self.spec, items) \
                if isinstance(self.parent, AllSettings) else self.menu.save({(self.section, self.key): items})


# ── Programs and the menu ────────────────────────────────────────────────────

class ProgramsAndMenu(Screens):
    def run(self) -> None:
        from .programs import REGISTRY
        tty = self.tty
        while True:
            on = self.config["station"]["programs"]
            names = [n for n in REGISTRY if n != "telex"]
            width = min(max(len(REGISTRY[n].title) for n in names), tty.width - 10)
            tty.newline()
            tty.line("PROGRAMS")
            for n, name in enumerate(names, 1):
                program = REGISTRY[name]
                tty.line(f"{n:>3}  {program.title[:width]:<{width}}  {'ON' if name in on else 'OFF'}")
            tty.line("     (TELEX IS SWITCHED ON AND OFF IN TELEX SETTINGS.)")
            answer = self.ask("NUMBER TO SWITCH ON OR OFF, M FOR THE MENU ORDER, OR CAR RET: ") or ""
            if not answer:
                return
            if answer.startswith("M"):
                self.menu_order()
                continue
            if not answer.isdigit() or not 1 <= int(answer) <= len(names):
                tty.line("NOT UNDERSTOOD.")
                continue
            name = names[int(answer) - 1]
            want = name not in on
            if not want and len([n for n in on if n != "telex"]) <= 1:
                tty.line("AT LEAST ONE PROGRAM MUST STAY ON.")
                continue
            self.station.set_program(name, want)
            self.menu.save({("station", "programs"): list(self.config["station"]["programs"])})
            tty.line(f"{REGISTRY[name].title} IS {'ON' if want else 'OFF'}.")

    def entries(self) -> list:
        import copy
        return copy.deepcopy(self.config["station"]["menu"])  # changed only once checked

    def describe(self, entry) -> str:
        from .programs import REGISTRY
        if isinstance(entry, str):
            program = REGISTRY.get(entry)
            return f"{program.key}  {program.title}" if program else entry.upper()
        inside = ", ".join(REGISTRY[p].title for p in entry.get("programs", []) if p in REGISTRY)
        return f"{entry.get('key', '?')}  {entry.get('title', '')}  ({inside})"

    def menu_order(self) -> None:
        tty = self.tty
        while True:
            entries = self.entries()
            tty.newline()
            tty.line("MENU ORDER")
            for n, entry in enumerate(entries, 1):
                tty.paragraph(f"{n:>3}  {self.describe(entry)}", subsequent_indent="        ")
            answer = (self.ask("O MOVE  T RENAME A SUBMENU  I PUT A PROGRAM IN A SUBMENU  "
                               "X TAKE ONE OUT, OR CAR RET: ") or "")[:1]
            if not answer:
                return
            if answer == "O":
                a, b = self.number("MOVE NUMBER: ", entries), self.number("TO PLACE: ", entries)
                if a is None or b is None:
                    continue
                entries.insert(b, entries.pop(a))
            elif answer == "T":
                i = self.number("SUBMENU NUMBER: ", entries)
                if i is None or not isinstance(entries[i], dict):
                    tty.line("THAT IS NOT A SUBMENU.")
                    continue
                title = clean_text(self.ask("NEW TITLE: ") or "", 40)
                if not title:
                    continue
                entries[i] = {**entries[i], "title": title}
            elif answer in "IX":
                if not self.move_program(entries, into=answer == "I"):
                    continue
            else:
                tty.line("NOT UNDERSTOOD.")
                continue
            self.save_menu(entries)

    def number(self, prompt: str, entries: list) -> int | None:
        answer = self.ask(prompt) or ""
        if answer.isdigit() and 1 <= int(answer) <= len(entries):
            return int(answer) - 1
        self.tty.line("NOT UNDERSTOOD.")
        return None

    def move_program(self, entries: list, into: bool) -> bool:
        """Put a program into a submenu, or take it out to the main menu."""
        from .programs import REGISTRY
        tty = self.tty
        letter = (self.ask("PROGRAM LETTER: ") or "")[:1]
        program = next((n for n, p in REGISTRY.items() if p.key == letter and n != "telex"), None)
        if program is None:
            tty.line("NO PROGRAM HAS THAT LETTER.")
            return False
        if into:
            i = self.number("INTO SUBMENU NUMBER: ", entries)
            if i is None or not isinstance(entries[i], dict):
                tty.line("THAT IS NOT A SUBMENU.")
                return False
            target = entries[i]
            if program in entries:
                entries.remove(program)
            for e in entries:
                if isinstance(e, dict) and e is not target:
                    e["programs"] = [p for p in e.get("programs", []) if p != program]
            if program not in target.get("programs", []):
                target["programs"] = [*target.get("programs", []), program]
            return True
        for k, e in enumerate(entries):
            if isinstance(e, dict) and program in e.get("programs", []):
                e["programs"] = [p for p in e["programs"] if p != program]
                entries.insert(k + 1, program)
                return True
        tty.line("THAT PROGRAM IS NOT IN A SUBMENU.")
        return False

    def save_menu(self, entries: list) -> None:
        """Check the menu works (no two entries on one letter), then use it."""
        from .programs import build_menu
        entries = [e for e in entries if isinstance(e, str) or e.get("programs")]  # no empty submenus
        trial = {**self.config, "station": {**self.config["station"], "menu": entries}}
        try:  # build_menu stops the station on a bad menu; here it only refuses
            built = build_menu(trial, self.station.programs)
        except SystemExit:
            built = None
        keys = [e.key for e in built or []]
        if built is None or len(keys) != len(set(keys)):
            self.tty.line("TWO ENTRIES WOULD SHARE A LETTER. NOTHING CHANGED.")
            return
        self.menu.save({("station", "menu"): entries})
        self.station.entries = built
        self.station.by_key = {e.key: e for e in built}
        self.tty.line("SAVED. THE MENU IS CHANGED.")


# ── Weather place ────────────────────────────────────────────────────────────

class WeatherPlace(Screens):
    def run(self) -> None:
        from .wizard import geocode
        tty = self.tty
        w = self.config["weather"]
        tty.line(f"WEATHER PLACE: {w['place']} ({w['latitude']}, {w['longitude']})")
        tty.line("THE FORECAST COMES FROM THE US NATIONAL WEATHER SERVICE: US PLACES ONLY.")
        town = self.ask("TOWN TO LOOK FOR, OR CAR RET: ")
        if not town:
            return
        try:
            places = [p for p in geocode(town.title()) if p["country"] == "US"][:5]
        except Exception as exc:
            log.warning("weather place lookup: %s", exc)
            tty.line("THE PLACE LOOKUP DID NOT ANSWER. TRY AGAIN LATER.")
            return
        if not places:
            tty.line("NO US TOWN BY THAT NAME.")
            return
        for n, p in enumerate(places, 1):
            tty.line(f"  {n}  {p['name']}, {p['region']}".upper())
        answer = self.ask("NUMBER, OR CAR RET: ") or ""
        if not answer.isdigit() or not 1 <= int(answer) <= len(places):
            tty.line("NOTHING CHANGED.")
            return
        p = places[int(answer) - 1]
        place = clean_text(f"{p['name']}, {p['region']}", 40)
        self.menu.save({("weather", "place"): place, ("weather", "latitude"): p["latitude"],
                        ("weather", "longitude"): p["longitude"]})
        tty.line(f"THE WEATHER IS NOW FOR {place}.")


# ── News wires ───────────────────────────────────────────────────────────────

CATALOGUE = [  # tested feeds, offered at the Teletype (any feed can be added by its address)
    {"name": "WORLD NEWS - BBC", "url": "https://feeds.bbci.co.uk/news/world/rss.xml"},
    {"name": "UNITED STATES NEWS - NPR", "url": "https://feeds.npr.org/1001/rss.xml"},
    {"name": "SCIENCE AND NATURE - BBC",
     "url": "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml"},
    {"name": "HISTORY AND CULTURE - SMITHSONIAN", "url": "https://www.smithsonianmag.com/rss/latest_articles/"},
    {"name": "SPACE - NASA", "url": "https://www.nasa.gov/news-release/feed/"},
    {"name": "UNITED STATES - PBS", "url": "https://www.pbs.org/newshour/feeds/rss/headlines"},
    {"name": "WORLD - THE GUARDIAN", "url": "https://www.theguardian.com/world/rss"},
    {"name": "TECHNOLOGY - BBC", "url": "https://feeds.bbci.co.uk/news/technology/rss.xml"},
]


class NewsWires(Screens):
    def run(self) -> None:
        tty = self.tty
        while True:
            feeds = list(self.config["news"]["feeds"])
            followed = self.config["idle"]["wires"]
            tty.newline()
            tty.line(f"NEWS WIRES: {len(feeds)}   (IDLE MODE FOLLOWS: {'ALL' if not followed else len(followed)})")
            for n, f in enumerate(feeds, 1):
                mark = "  (IDLE)" if not followed or f["name"] in followed else ""
                tty.line(f"{n:>3}  {f['name']}{mark}"[: tty.width])
            answer = (self.ask("A ADD  R REMOVE  O MOVE  I IDLE MODE ON OR OFF, OR CAR RET: ") or "")[:1]
            if not answer:
                return
            if answer == "A":
                self.add(feeds)
            elif answer in "ROI" and feeds:
                n = self.ask("WIRE NUMBER: ") or ""
                if not n.isdigit() or not 1 <= int(n) <= len(feeds):
                    tty.line("NOT UNDERSTOOD.")
                    continue
                i = int(n) - 1
                if answer == "R":
                    if len(feeds) == 1:
                        tty.line("THE LAST WIRE STAYS. ADD ANOTHER FIRST.")
                        continue
                    gone = feeds.pop(i)
                    self.save(feeds, [w for w in followed if w != gone["name"]])
                elif answer == "O":
                    to = self.ask("TO PLACE: ") or ""
                    if not to.isdigit() or not 1 <= int(to) <= len(feeds):
                        tty.line("NOT UNDERSTOOD.")
                        continue
                    feeds.insert(int(to) - 1, feeds.pop(i))
                    self.save(feeds, followed)
                else:
                    names = [f["name"] for f in feeds]
                    now = set(followed or names)
                    now ^= {names[i]}
                    if not now:
                        tty.line("IDLE MODE NEEDS ONE WIRE AT LEAST.")
                        continue
                    self.save(feeds, [] if now == set(names) else [n for n in names if n in now])
            else:
                tty.line("NOT UNDERSTOOD.")

    def add(self, feeds: list) -> None:
        tty = self.tty
        have = {f["url"] for f in feeds}
        offer = [f for f in CATALOGUE if f["url"] not in have]
        for n, f in enumerate(offer, 1):
            tty.line(f"  {n}  {f['name']}")
        tty.line("  W  ANOTHER WIRE, BY ITS ADDRESS")
        answer = self.ask("CHOICE, OR CAR RET: ") or ""
        if answer.isdigit() and 1 <= int(answer) <= len(offer):
            new = dict(offer[int(answer) - 1])
        elif answer.startswith("W"):
            url = parse_value(Spec("url"), self.ask("ADDRESS OF THE FEED: ") or "")
            if not url:
                tty.line("THAT IS NOT A WEB ADDRESS.")
                return
            name = clean_text(self.ask("NAME FOR THE WIRE: ") or "", 40)
            if not name:
                tty.line("A WIRE NEEDS A NAME.")
                return
            new = {"name": name, "url": url}
        else:
            return
        if len(feeds) >= 20:
            tty.line("TWENTY WIRES ARE THE MOST.")
            return
        if new["name"] in {f["name"] for f in feeds}:
            tty.line("A WIRE HAS THAT NAME ALREADY.")
            return
        tty.line("TRYING THE WIRE...")
        from .programs.news import fetch_feed
        news = self.config["news"]
        try:
            stories = fetch_feed(new["url"], news["timeout"], news["user_agent"])
        except Exception as exc:
            log.info("feed %s not added: %s", new["url"], exc)
            stories = []
        if not stories:
            tty.line("NO NEWS CAME FROM THAT ADDRESS. NOT ADDED.")
            return
        tty.paragraph(f"IT WORKS: {len(stories)} STORIES, THE LATEST: {stories[0].title}")
        self.save(feeds + [new], self.config["idle"]["wires"])

    def save(self, feeds: list, wires: list) -> None:
        self.menu.save_feeds(feeds)
        self.menu.save({("idle", "wires"): wires})
        self.tty.line("SAVED. THE NEWS MENU USES IT NOW; IDLE MODE AFTER A RESTART.")


# ── The machine ──────────────────────────────────────────────────────────────

class Machine(Screens):
    def run(self) -> None:
        tty = self.tty
        while True:
            d, p = self.config["device"], self.config["printer"]
            where = "SIMULATOR" if d["mode"] == "sim" else f"PORT {d['port']}".upper()
            tty.newline()
            tty.line(f"MACHINE: {where}, {d['baud']} BAUD, {p['code'].upper()} CODE, {p['width']} COLUMNS")
            tty.line("  P  PORT")
            tty.line("  C  CALIBRATE")
            tty.line("  T  LINE TESTS")
            choice = (self.ask("CHOICE, OR CAR RET: ") or "")[:1]
            if not choice:
                return
            if choice == "P":
                self.port()
            elif choice == "C":
                self.calibrate()
            elif choice == "T":
                self.tests()
            else:
                tty.line("NOT UNDERSTOOD.")

    def port(self) -> None:
        from .ports import list_ports
        tty = self.tty
        try:
            ports = list(list_ports().items())
        except Exception as exc:
            log.warning("ports: %s", exc)
            ports = []
        tty.line("SERIAL PORTS ON THIS COMPUTER:")
        for n, (device, about) in enumerate(ports, 1):
            tty.line(f"  {n}  {device}  {about}".upper()[: tty.width])
        if not ports:
            tty.line("  NONE FOUND.")
        tty.line("  S  THE SIMULATOR (NO TELETYPE)")
        answer = self.ask("CHOICE, OR CAR RET: ") or ""
        if answer.isdigit() and 1 <= int(answer) <= len(ports):
            device = ports[int(answer) - 1][0]
            if device == self.config["device"]["port"] and self.config["device"]["mode"] == "serial":
                tty.line("THAT IS THE PORT IN USE.")
                return
            self.machine_change({("device", "mode"): "serial", ("device", "port"): device})
        elif answer.startswith("S"):
            tty.paragraph("WITH THE SIMULATOR, THIS TELETYPE IS NO LONGER USED UNTIL THE PORT IS "
                          "SET AGAIN ON THE COMPUTER.")
            self.machine_change({("device", "mode"): "sim"})

    def tests(self) -> None:
        from .diagnostics import TESTS, run_diagnostics
        tty = self.tty
        names = list(TESTS)
        for n, name in enumerate(names, 1):
            tty.line(f"  {n:>2}  {TESTS[name].title}")
        tty.line("  A   ALL OF THEM")
        answer = self.ask("CHOICE, OR CAR RET: ") or ""
        if answer.startswith("A"):
            chosen = names
        elif answer.isdigit() and 1 <= int(answer) <= len(names):
            chosen = [names[int(answer) - 1]]
        else:
            return
        results = run_diagnostics(tty, self.config, chosen,
                                  operator_input=lambda prompt: tty.read_line(prompt, timeout=TIMEOUT) or "")
        tty.start_line()
        for name, result, notes in results:
            tty.line(f"{TESTS[name].title}: {result} {notes}".upper()[: tty.width])

    def calibrate(self) -> None:
        from .calibration import STEPS
        tty = self.tty
        if not (self.config.get("runtime") or {}).get("config_path"):
            tty.paragraph("THIS STATION HAS NO SETTINGS FILE: RUN SETUP ON THE COMPUTER.")
            return
        names = [n for n in STEPS if n != "speed"]
        tty.paragraph("CALIBRATION MEASURES THIS MACHINE STEP BY STEP. THE SPEED STEP IS LEFT OUT: "
                      "IF YOU CAN READ THIS, THE SPEED IS RIGHT.")
        for n, name in enumerate(names, 1):
            tty.line(f"  {n}  {STEPS[name].title}")
        tty.line("  A  ALL OF THEM")
        answer = self.ask("CHOICE, OR CAR RET: ") or ""
        if answer.startswith("A"):
            chosen = names
        elif answer.isdigit() and 1 <= int(answer) <= len(names):
            chosen = [names[int(answer) - 1]]
        else:
            return
        from . import trial
        trial.begin(self.config)
        saved = TeletypeCalibration(self.station).run(chosen, safety=False)
        if not saved:
            trial.keep(self.config)  # nothing was written: nothing to try
            return
        tty = self.station.tty
        tty.paragraph("THE STATION RESTARTS WITH THE NEW SETTINGS AND ASKS FOR OK.")
        self.restart()


NAMES = {'"': "QUOTATION MARK", "+": "PLUS SIGN", "$": "DOLLAR SIGN", "!": "EXCLAMATION MARK",
         "&": "AMPERSAND", "#": "NUMBER SIGN", ";": "SEMICOLON", "=": "EQUALS SIGN",
         "'": "APOSTROPHE", "%": "PERCENT SIGN", "/": "SLASH", "(": "LEFT BRACKET"}


def teletype_on(cfg: dict, link, like):
    """A Teletype on a link that is already open, with the codes cfg asks for."""
    from functools import partial
    from .baudot import BaudotCodec
    from .terminal import Teletype
    prn, dev = cfg["printer"], cfg["device"]
    if dev["protocol"] == "ascii":
        from .baudot import AsciiCodec
        factory = partial(AsciiCodec, prn["code"])
    else:
        factory = partial(BaudotCodec, prn["code"], prn["unshift_on_space"])
    return Teletype(link, factory, width=prn["width"], cr_fill=prn["cr_fill"],
                    echo_input=dev["echo_input"], stop_on_break=like.stop_on_break,
                    bell=cfg.get("bell"), answerback=like.answerback,
                    tear_lines=prn.get("tear_lines", True), tear_feed=prn.get("tear_feed", 6))


class TeletypeCalibration(Calibration):
    """Calibration run from SETTINGS: its questions and notes print on the
    paper and the answers are typed on the Teletype, over the link the
    station already has open."""

    def __init__(self, station):
        link, like = station.tty.link, station.tty
        path = Path(station.config["runtime"]["config_path"])
        super().__init__(station.config, lambda cfg: teletype_on(cfg, link, like),
                         calibration_path(station.config, path), ask=self._ask_paper,
                         say=self._say_paper, key_timeout=TIMEOUT)

    def _ask_paper(self, prompt: str) -> str:
        prompt = prompt.removeprefix("[calibrate] ").strip()
        return self.tty.read_line(prompt + " ", timeout=TIMEOUT) or ""

    def _say_paper(self, text: str) -> None:
        for line in text.splitlines():
            line = line.removeprefix("[calibrate] ").strip()
            if line:
                self.tty.paragraph(line)

    def reopen(self) -> None:
        self.tty = self.open_tty(self.config)  # the same link: it stays open

    def confirm(self) -> None:
        pass  # the station restarts and asks for OK instead (trial.py)

    def step_typebox(self) -> None:
        """On paper, both lists would print in this machine's own figures, so
        one key is printed and its two possible signs are named in words."""
        us, ita = table_for("us"), table_for("ita2")
        for letter in "ZSFHJV":
            code = code_for(letter, "us")[0]
            a, b = us[code][1], ita[code][1]
            if a in NAMES and b in NAMES and a != b:
                break
        else:
            self.record("typebox", "SKIP", "no key tells them apart")
            return
        self.raw([LTRS, FIGS, code, LTRS])
        answer = self.choose(f"Did it print a {NAMES[a]} (type U) or a {NAMES[b]} (type I)? "
                             "N for neither:", {"u": "us", "i": "ita2", "n": None})
        if answer is None:
            self.record("typebox", "FAIL", "matched neither")
            return
        self.set("printer", "code", answer)
        self.record("typebox", "PASS", answer)


# ── The log ──────────────────────────────────────────────────────────────────

def secrets_in(config: dict) -> list[str]:
    values = [config["relay"].get("token", ""), config["relay"].get("station_key", ""),
              config["telex"].get("key", ""),
              str(config["station"].get("operator_code", ""))]
    return [v for v in values if v and len(v) >= 3]


def print_log(screens: Screens, lines: int = 15) -> None:
    tty = screens.tty
    path = Path(screens.config["station"]["log_dir"]) / "station.log"
    try:
        with path.open("rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - 20000))
            tail = fh.read().decode("utf-8", "replace").splitlines()[-lines:]
    except OSError:
        tty.line("THERE IS NO LOG YET.")
        return
    hide = secrets_in(screens.config)
    tty.line(f"THE LAST {len(tail)} LINES OF THE LOG:")
    for line in tail:
        for secret in hide:
            line = re.sub(re.escape(secret), "(HIDDEN)", line, flags=re.IGNORECASE)
        line = re.sub(r"(Bearer\s+)\S+", r"\1(HIDDEN)", line)
        tty.paragraph(line.upper(), subsequent_indent="    ")
