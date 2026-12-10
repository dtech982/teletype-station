"""ttystation setup: from a fresh install to a working station, one step at a
time, in plain language.

1. check     the software is complete
2. safety    is the machine here? the safety checklist
3. port      finds the interface's port by watching it appear when plugged in
4. details   station name, town for the weather, Wi-Fi name, relay owner's token
5. save      writes config.toml, keeping its comments; the old one is kept as .bak
6. calibrate the calibration steps (ttystation calibrate)
7. test      a test line printed with the saved settings
8. ready     doctor's checks, a STATION READY sheet, and an offer to start

Progress is saved after each step, so an interrupted setup continues where it
stopped. Without a machine, setup prepares the simulator and skips 3, 6 and 7.
"""

from __future__ import annotations

import getpass
import json
import re
import time
import urllib.parse
from pathlib import Path
from typing import Callable

from .baudot import BaudotCodec
from .calibration import SAFETY
from .config import EXAMPLE, load_config
from .ports import list_ports, port_problem
from .terminal import Teletype
from .text import sanitize, stamp
from .tomledit import update_toml

STEPS = ["check", "safety", "port", "details", "save", "calibrate", "test", "ready"]
MACHINE_ONLY = {"port", "calibrate", "test"}
PLUG_WAIT = 10  # seconds to wait for a port to appear after plugging in



def relay_problem(url: str, token: str) -> str:
    """Why the relay will not work with this token, or "" if it does."""
    from .relay_client import RelayBoard
    board = RelayBoard(url, token, check_timeout=8)
    return "" if board.healthy() else board.problem

class SetupAbort(Exception):
    """Setup cannot continue until something is fixed."""


def geocode(name: str, count: int = 5) -> list[dict]:
    """Places matching a town name, via the free Open-Meteo lookup (no key)."""
    from .net import fetch
    query = urllib.parse.urlencode({"name": name, "count": count, "language": "en", "format": "json"})
    data = json.loads(fetch(f"https://geocoding-api.open-meteo.com/v1/search?{query}", 8, "ttystation-setup"))
    return [{"name": r["name"], "region": r.get("admin1", ""), "country": r.get("country_code", ""),
             "latitude": round(r["latitude"], 4), "longitude": round(r["longitude"], 4),
             "kind": r.get("feature_code", "")}   # PPL... a town; AIRP an airport, and so on
            for r in data.get("results") or []]


class Setup:
    def __init__(self, config_path: Path, open_tty: Callable[[dict], Teletype],
                 ask: Callable[[str], str] = input, say: Callable[[str], None] = print,
                 secret: Callable[[str], str] = getpass.getpass,
                 ports: Callable[[], dict] = list_ports,
                 open_port: Callable[[str, float], str | None] = port_problem,
                 find_place: Callable[[str], list[dict]] = geocode,
                 run_doctor: Callable[[dict, Path], int] | None = None,
                 sleep: Callable[[float], None] = time.sleep,
                 check_token: Callable[[str, str], str] | None = None):
        self.path = Path(config_path)
        self.progress_file = self.path.parent / ".setup-progress.json"
        self.open_tty = open_tty
        self._ask, self._say, self._secret = ask, say, secret
        self.ports, self.open_port, self.find_place = ports, open_port, find_place
        self.check_token = check_token or relay_problem
        self.run_doctor = run_doctor
        self.sleep = sleep
        self.config: dict = {}
        self.updates: dict[tuple[str, str], object] = {}
        self.progress = {"done": [], "machine": True}
        self.start_now = False

    # Talking -----------------------------------------------------------

    def say(self, text: str = "") -> None:
        self._say("\n".join(f"[setup] {line}" if line else "" for line in text.splitlines()) or "")

    def ask(self, prompt: str) -> str:
        *before, last = prompt.splitlines()
        if before:
            self.say("\n".join(before))
        return self._ask(f"[setup] {last} ").strip()

    def choose(self, prompt: str, options: dict[str, object]):
        while True:
            answer = self.ask(prompt).lower()
            if answer[:1] in options:
                return options[answer[:1]]
            self.say(f"Please answer {', '.join(options)}.")

    def pick(self, items: list[str], extra: dict[str, tuple[str, object]]) -> object:
        """Choose one of a numbered list (returns its index), or one of the
        extra letters: {letter: (meaning, value)} (returns the value)."""
        for i, item in enumerate(items, start=1):
            self.say(f"  {i}  {item}")
        others = ", ".join(f"[{k}] to {meaning}" for k, (meaning, _) in extra.items())
        prompt = "Type a number" if items else "Type"
        while True:
            answer = self.ask(f"{prompt}{', or ' + others if others else ''}:").lower()
            if items and answer.isdigit() and 1 <= int(answer) <= len(items):
                return int(answer) - 1
            if answer[:1] in extra:
                return extra[answer[:1]][1]
            self.say("Please choose from the list.")

    # Progress ----------------------------------------------------------

    def load_progress(self) -> None:
        try:
            saved = json.loads(self.progress_file.read_text())
        except (OSError, ValueError):
            return
        done = [s for s in saved.get("done", []) if s in STEPS]
        if "save" not in done:  # answers not saved yet: ask them again
            done = [s for s in done if s in ("check", "safety")]
        if not done:
            return
        last = done[-1]
        if self.choose(f"Setup stopped last time after the '{last}' step. [c]ontinue, or [s]tart over?",
                       {"c": True, "s": False}):
            self.progress = {"done": done, "machine": bool(saved.get("machine", True))}

    def mark(self, step: str) -> None:
        self.progress["done"].append(step)
        self.progress_file.write_text(json.dumps(self.progress))

    # Steps -------------------------------------------------------------

    def step_check(self) -> None:
        self.say("Welcome. This sets up the Teletype station, one step at a time.\n"
                 "Answer the questions here on this computer. Ctrl+C pauses setup; run\n"
                 "ttystation setup again to continue.")
        import importlib.util
        if importlib.util.find_spec("serial") is None:
            raise SetupAbort("pyserial is missing. Run: pip install -e .   then run setup again.")
        if importlib.util.find_spec("fastapi") is None:
            self.say("\nNote: the photo page is not installed. Photo printing stays off until you\n"
                     'run: pip install -e ".[web]"')

    def step_safety(self) -> None:
        machine = self.choose("\nIs the Teletype and its interface here and plugged in to power?\n"
                              "[y]es, or [n]o: set up the on-screen simulator for now:", {"y": True, "n": False})
        self.progress["machine"] = machine
        if not machine:
            self.updates[("device", "mode")] = "sim"
            self.say("The simulator shows on this screen what the machine would print. Run setup\n"
                     "again when the machine is here.")
            return
        self.say("\n" + SAFETY)
        if not self.choose("Have you checked all three? [y]es [n]o:", {"y": True, "n": False}):
            raise SetupAbort("Check the list above, then run ttystation setup again.")

    def step_port(self) -> None:
        while True:
            port = self.find_port()
            problem = self.open_port(port, self.config["device"]["baud"])
            if not problem:
                break
            self.say(problem)
            if not self.choose("[r]etry, or [u]se it anyway:", {"r": True, "u": False}):
                break
        self.say(f"Using {port}.")
        self.updates[("device", "mode")] = "serial"
        self.updates[("device", "port")] = port

    def find_port(self) -> str:
        self.ask("\nTo find the interface: unplug its USB cable from this computer, then press Enter.")
        before = self.ports()
        self.ask("Now plug it back in, then press Enter.")
        new: dict[str, str] = {}
        end = time.monotonic() + PLUG_WAIT
        while True:
            after = self.ports()
            new = {d: desc for d, desc in after.items() if d not in before}
            if new or time.monotonic() >= end:
                break
            self.sleep(0.5)
        if len(new) == 1:
            port, desc = next(iter(new.items()))
            self.say(f"Found it: {port}" + (f"  ({desc})" if desc else ""))
            return port
        if new:
            self.say("More than one port appeared. Which is the Teletype interface?")
            names = list(new)
            return names[self.pick([f"{d}  {new[d]}" for d in names], {})]
        self.say("No new port appeared.")
        everything = self.ports()
        if not everything:
            self.say("This computer sees no serial ports at all. Check the cable, and whether the\n"
                     "interface needs a driver (for example FTDI, CH340 or Prolific).")
        else:
            self.say("Ports this computer has now:")
        names = list(everything)
        choice = self.pick([f"{d}  {everything[d]}" for d in names],
                           {"r": ("try unplugging again", "retry"), "t": ("type a port name", "type")})
        if choice == "retry":
            return self.find_port()
        if choice == "type":
            return self.ask("Port name (e.g. COM3 or /dev/ttyUSB0):")
        return names[choice]

    def step_details(self) -> None:
        cfg = self.config
        charset = BaudotCodec(cfg["printer"]["code"]).charset - {"\a", "\r", "\n"}
        name = self.ask(f"\nStation name, printed at the top of each visit [{cfg['station']['name']}]:")
        name = sanitize(name, charset).strip()
        if name:
            self.updates[("station", "name")] = name

        current = str(cfg["station"].get("operator_code", "")).strip()
        code = self.ask("\nOperator code: opens SETTINGS at the Teletype (type SETTINGS at the menu),\n"
                        "and is needed to install updates from it. Letters and figures, set here only\n"
                        f"[{'Enter keeps the current one' if current else 'Enter for none'}]:")
        code = re.sub(r"[^A-Za-z0-9]", "", code).upper()
        if code:
            self.updates[("station", "operator_code")] = code

        if "weather" in cfg["station"]["programs"]:
            self.choose_place()

        if "photo" in cfg["station"]["programs"]:
            wifi = self.ask("\nName of the Wi-Fi network for visitors' phones, printed with the photo\n"
                            f"address when the internet is down [{cfg['photo']['wifi_name'] or 'none'}]:")
            if wifi:
                self.updates[("photo", "wifi_name")] = sanitize(wifi, charset).strip()
            self.ask_token()

    def ask_token(self) -> None:
        """The relay token, checked with the relay as soon as it is given. The
        prompt hides what is pasted, so a wrong paste would go unseen."""
        url, existing = self.config["relay"]["url"], self.config["relay"]["token"].strip()
        if existing:
            problem = self.check_token(url, existing)
            if not problem:
                self.say("The relay token is set, and the relay accepts it.")
                return
            if "token" not in problem:
                self.say(f"A relay token is set, but it could not be checked now ({problem}); keeping it.")
                return
            self.say("The relay token in the settings does not work: the relay rejects it.")
        for _ in range(3):
            token = self._secret("[setup] Photos from any phone work without a token: the station signs up\n"
                                 "[setup] with the relay by itself. Only the relay's owner has a token\n"
                                 "[setup] (STATION_TOKEN on Vercel). Owner's token (paste it; it will not\n"
                                 "[setup] show), or press Enter to skip: ").strip()
            if not token:
                if existing:
                    self.say("Keeping the old token. Photos use the Wi-Fi page until it is fixed.")
                return
            if len(token) < 16 or any(ch.isspace() for ch in token):
                self.say("That does not look like the token: it is one long run of letters and figures,\n"
                         "with no spaces. Copy STATION_TOKEN from Vercel (Settings, Environment\n"
                         "Variables) and paste it again.")
                continue
            problem = self.check_token(url, token)
            if not problem:
                self.updates[("relay", "token")] = token
                self.say("The relay accepts the token.")
                return
            if "token" in problem:
                self.say("The relay rejects that token. Copy STATION_TOKEN from Vercel (Settings,\n"
                         "Environment Variables) and paste it again.")
                continue
            self.updates[("relay", "token")] = token
            self.say(f"Could not check the token now ({problem}); saving it.\n"
                     "ttystation doctor checks it again later.")
            return
        self.say("Skipping the token. The station uses its own key with the relay instead.")

    def choose_place(self) -> None:
        w = self.config["weather"]
        while True:
            town = self.ask(f"\nTown for the weather report, US only [{w['place']}]:")
            if not town:
                return
            try:
                places = [p for p in self.find_place(town) if p["country"] == "US"]
            except Exception:
                self.say("Could not look that up (no internet?). Keeping the current place; set\n"
                         "[weather] latitude and longitude in config.toml later if needed.")
                return
            if not places:
                self.say("No US town by that name. Try again, or press Enter to keep the current one.")
                continue
            labels = [f"{p['name']}, {p['region']}" for p in places]
            choice = self.pick(labels, {"a": ("search again", "again")})
            if choice == "again":
                continue
            place = places[choice]
            self.updates[("weather", "place")] = labels[choice].upper()
            self.updates[("weather", "latitude")] = place["latitude"]
            self.updates[("weather", "longitude")] = place["longitude"]
            return

    def step_save(self) -> None:
        if self.path.is_file():
            text = self.path.read_text()
            backup = self.path.with_name(self.path.name + ".bak")
            backup.write_text(text)
            kept = f" (the previous version is in {backup.name})"
        else:
            text = EXAMPLE.read_text() if EXAMPLE.is_file() else "# Teletype station settings\n"
            kept = ""
            self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.updates:
            text = update_toml(text, self.updates)
        self.path.write_text(text)
        self.say(f"\nSaved the settings to {self.path}{kept}.")
        self.config, _ = load_config(str(self.path))

    def step_calibrate(self) -> None:
        from .calibration import STEPS as CAL_STEPS, Calibration, calibration_path
        self.say("\nNow calibration: the machine prints test patterns and you say what you see.")
        while True:
            cal = Calibration(self.config, self.open_tty, calibration_path(self.config, self.path),
                              ask=self._ask, say=self._say)
            try:
                saved = cal.run(list(CAL_STEPS), safety=False)
            finally:
                cal.tty.close()
            if saved:
                break
            if not self.choose("Calibration did not finish. [r]etry, or [s]kip for now (run\n"
                               "ttystation calibrate later)?", {"r": True, "s": False}):
                break
        self.config, _ = load_config(str(self.path))

    def step_test(self) -> None:
        from .diagnostics import run_diagnostics
        self.say("\nA last print with the saved settings.")
        tty = self.open_tty(self.config)
        try:
            results = run_diagnostics(tty, self.config, ["fox"], operator_input=self._ask)
        finally:
            tty.close()
        if results and results[0][1] == "FAIL":
            self.say("If letters are wrong or smeared, run ttystation calibrate again. The README's\n"
                     "troubleshooting table lists common causes.")

    def step_ready(self) -> None:
        if self.run_doctor:
            self.say("\nChecking everything:")
            self.run_doctor(self.config, self.path)
        cfg = self.config
        tty = self.open_tty(cfg)
        try:
            tty.start_line()
            tty.rule()
            tty.line("STATION READY")
            tty.line(f"{cfg['station']['name']}  {stamp()}")
            tty.newline()
            tty.line("TO START THE STATION:  TTYSTATION")
            tty.line("TO CHECK EVERYTHING:   TTYSTATION DOCTOR")
            tty.rule()
            tty.newline(cfg["banner"]["feed_lines"])
        finally:
            tty.close()
        self.say("\nSetup is complete.\n"
                 "  Start the station:   ttystation\n"
                 "  Check everything:    ttystation doctor"
                 + ("\n  Redo calibration:    ttystation calibrate" if self.progress["machine"] else ""))
        self.start_now = self.choose("Start the station now? [y]es [n]o:", {"y": True, "n": False})

    # Running -----------------------------------------------------------

    def load_settings(self) -> None:
        """Read the current settings. A damaged file is set aside on request,
        so setup can start fresh."""
        try:
            self.config, _ = load_config(str(self.path) if self.path.is_file() else None, fallback=False)
            return
        except SystemExit as exc:
            self.say(str(exc))
        broken = self.path.with_name(self.path.name + ".broken")
        if not self.choose(f"Set {self.path.name} aside as {broken.name} and start fresh? [y]es [n]o:",
                           {"y": True, "n": False}):
            raise SetupAbort("Fix the file, then run ttystation setup again.")
        self.path.replace(broken)
        self.config, _ = load_config(None, fallback=False)

    def run(self) -> bool:
        """Run the remaining steps. Returns True if the station should start."""
        try:
            self.load_settings()
            self.load_progress()
        except (SetupAbort, KeyboardInterrupt, EOFError) as exc:
            self.say(f"\n{exc}" if isinstance(exc, SetupAbort) else "")
            return False
        try:
            for step in STEPS:
                if step in self.progress["done"]:
                    continue
                if step in MACHINE_ONLY and not self.progress["machine"]:
                    self.mark(step)
                    continue
                getattr(self, f"step_{step}")()
                self.mark(step)
        except SetupAbort as exc:
            self.say(f"\n{exc}")
            return False
        except (KeyboardInterrupt, EOFError):
            self.say("\nSetup paused. Run ttystation setup again to continue where you stopped.")
            return False
        self.progress_file.unlink(missing_ok=True)
        return self.start_now
