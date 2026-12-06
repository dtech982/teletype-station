"""Calibration: measure the connected Teletype and save settings that suit it.

    ttystation calibrate                      # every step
    ttystation calibrate --steps width,crfill # some steps; keeps the rest
    ttystation calibrate --list

Patterns print on the Teletype; questions appear on the laptop, so a machine
that misprints can still be calibrated. Results are written to
calibration.toml, which is loaded on top of config.toml: hand-written settings
are never rewritten, and deleting the file undoes the calibration.
"""

from __future__ import annotations

import copy
import csv
import json
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from .baudot import BELL, CR, FIGS, LF, LTRS, SPACE, BaudotCodec, code_for, pulses, table_for
from .terminal import ConsoleLink, Teletype
from .text import stamp

# Common speeds for 5-level machines: (words per minute, baud).
SPEEDS = [(60, 45.45), (66, 50.0), (75, 56.88), (100, 74.2)]
# 8-level ASCII machines: a different code and speed this software does not drive.
ASCII_MODELS = {"33", "35", "37", "38", "40", "43"}
RULER_COLUMNS = 80   # the width test prints this far; a few digits may pile up at the margin
FEED_TEST_LINES = 10
MAX_FILL = 3
TYPE_BOX_KEYS = "SFHJZV"  # figures differ between US and ITA2; skips D (WRU on ITA2)

SAFETY = """\
Before starting, check:
  1. The interface's loop current matches what the machine's selector magnet
     is wired for (often 60 mA; some machines are wired for 20 mA). Too much
     current can overheat the magnet coils. The software cannot measure this.
  2. Paper and ribbon are loaded.
  3. You can reach the machine's motor switch.
At any time: Ctrl+C here stops sending within a second. If the machine clatters
continuously without printing, the loop is open (no current): switch the motor
off and check the wiring."""


class Abort(Exception):
    """Calibration cannot usefully continue."""


@dataclass
class Step:
    title: str
    purpose: str
    baudot_only: bool = False  # needs raw 5-bit codes, not an ASCII converter box


STEPS: dict[str, Step] = {
    "model": Step("MODEL", "Asks for the model on the nameplate; recorded, and used by About."),
    "speed": Step("SPEED", "Prints at 60, 66, 75 and 100 WPM until one is clean. Sets device.baud."),
    "unshift": Step("UNSHIFT ON SPACE", "Whether a space returns the machine to letters. Sets printer.unshift_on_space.", True),
    "typebox": Step("TYPE BOX", "US or international (ITA2) figures. Sets printer.code.", True),
    "width": Step("LINE WIDTH", "Prints a numbered ruler; you read the last clean column. Sets printer.width."),
    "crfill": Step("CARRIAGE RETURN DELAY", "Lines with 0 to 3 pause codes after a return. Sets printer.cr_fill.", True),
    "keyboard": Step("KEYBOARD", "Checks keys reach the computer, local printing, and a full typed row. Sets device.echo_input."),
    "break": Step("BREAK KEY", "Whether the BREAK key can stop printing. Sets device.stop_on_break."),
    "feed": Step("TEAR-OFF FEED", "Paper to feed so a printout clears the tear bar. Sets feed_lines."),
}


def toml_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(toml_value(v) for v in value) + "]"
    if isinstance(value, dict):  # an inline table, e.g. a submenu
        return "{ " + ", ".join(f"{k} = {toml_value(v)}" for k, v in value.items()) + " }"
    return json.dumps(str(value))  # a valid TOML basic string


def render_toml(sections: dict[str, dict]) -> str:
    out = ["# Written by `ttystation calibrate`. Loaded on top of config.toml.",
           "# Run calibrate again to redo it, or delete this file to undo it.", ""]
    for name in sorted(sections, key=lambda n: (n != "calibration", n)):
        out.append(f"[{name}]")
        out += [f"{key} = {toml_value(value)}" for key, value in sections[name].items()]
        out.append("")
    return "\n".join(out)


def calibration_path(config: dict, config_path: Path | None) -> Path:
    path = Path(config["station"].get("calibration_file") or "calibration.toml")
    if not path.is_absolute() and config_path is not None:
        path = config_path.parent / path
    return path


def startup_notice(config: dict, sim: bool) -> str | None:
    """A reminder for the operator when a real machine has not been calibrated
    on this port, or None."""
    dev = config["device"]
    if sim or dev["mode"] != "serial":
        return None
    meta = config.get("calibration") or {}
    if not meta:
        return "[calibration] this machine has not been calibrated. Run: ttystation calibrate"
    if meta.get("port") and meta["port"] != dev["port"]:
        return (f"[calibration] calibrated on {meta['port']}, but now on {dev['port']}. "
                "If the machine changed, run: ttystation calibrate")
    return f"[calibration] using {meta.get('file', 'calibration.toml')} from {meta.get('date', '?')}"


class Calibration:
    def __init__(self, config: dict, open_tty: Callable[[dict], Teletype], path: Path,
                 ask: Callable[[str], str] = input, say: Callable[[str], None] = print,
                 key_timeout: float = 60.0, break_wait: float = 10.0):
        self.config = copy.deepcopy(config)
        self.original = copy.deepcopy(config)
        self.open_tty = open_tty
        self.path = path
        self._ask = ask
        self._say = say
        self.key_timeout = key_timeout
        self.break_wait = break_wait
        self.tty = open_tty(self.config)
        self.changes: dict[tuple[str, str], object] = {}
        self.meta: dict = {}
        self.log: list[tuple[str, str, str]] = []
        self.keyboard_works: bool | None = None

    # Talking to the operator ------------------------------------------

    def say(self, text: str) -> None:
        self._say("\n".join(f"[calibrate] {line}" if line else "" for line in text.splitlines()))

    def ask(self, prompt: str) -> str:
        *before, last = prompt.splitlines()
        if before:
            self.say("\n".join(before))
        return self._ask(f"[calibrate] {last} ").strip()

    def choose(self, prompt: str, options: dict[str, object]):
        while True:
            answer = self.ask(prompt).lower()
            if answer[:1] in options:
                return options[answer[:1]]
            self.say(f"Please answer {', '.join(options)}.")

    def number(self, prompt: str, low: int, high: int, blank=None):
        while True:
            answer = self.ask(prompt)
            if not answer and blank is not None:
                return blank
            if answer.isdigit() and low <= int(answer) <= high:
                return int(answer)
            self.say(f"Please enter a number from {low} to {high}.")

    @property
    def sim(self) -> bool:
        return isinstance(self.tty.link, ConsoleLink)

    @property
    def baudot(self) -> bool:
        return self.config["device"]["protocol"] == "baudot"

    def record(self, step: str, result: str, notes: str = "") -> None:
        self.log.append((step, result, notes))

    # Settings ----------------------------------------------------------

    def set(self, section: str, key: str, value) -> None:
        self.changes[(section, key)] = value
        self.config[section][key] = value
        if section == "device" and key in ("baud", "protocol") or \
           section == "printer" and key in ("code", "unshift_on_space"):
            self.reopen()  # new link speed or new codecs
        elif (section, key) == ("printer", "width"):
            self.tty.width = value
        elif (section, key) == ("printer", "cr_fill"):
            self.tty.cr_fill = value
        elif (section, key) == ("device", "echo_input"):
            self.tty.echo_input = value

    def reopen(self) -> None:
        self.tty.close()
        self.tty = self.open_tty(self.config)

    # Raw output: patterns the codec would not produce ------------------

    def raw(self, codes) -> None:
        """Send codes as given, then return the carriage with generous fill.
        Afterwards the codec's idea of the shift is unknown, so reset it."""
        self.tty.link.write(bytes(codes) + bytes([CR, LF]) + bytes([LTRS]) * MAX_FILL)
        self.tty.tx.reset()
        self.tty.column = 0

    def codes(self, text: str, variant: str | None = None) -> bytes:
        """Letters-shift text as codes, with no leading shift code."""
        variant = variant or self.config["printer"]["code"]
        return bytes(code_for(ch, variant)[0] for ch in text)

    def fresh_line(self) -> None:
        self.raw([])

    # Keyboard input ----------------------------------------------------

    def read_keys(self, timeout: float | None = None) -> tuple[str, bytes] | None:
        """Read what is typed up to CAR RET. None if nothing arrived."""
        link = self.tty.link
        codec = BaudotCodec(self.config["printer"]["code"]) if self.baudot else self.tty.rx
        buf = bytearray()
        deadline = time.monotonic() + (timeout or self.key_timeout)
        while time.monotonic() < deadline:
            data = link.read(0.25)
            if not data:
                continue
            buf += data
            if self.baudot:
                done = any((b & 0x1F) in (CR, LF) for b in data)
            else:
                done = any(b in (13, 10) for b in data)
            if done:
                break
        if not buf:
            return None
        text = codec.decode(bytes(buf)) if self.baudot else bytes(buf).decode("ascii", "replace")
        if not self.sim:
            self.tty.column = 0  # the CAR RET returned the carriage
            self.tty.link.write(bytes([LF]) if self.baudot else b"\n")
        return text.split("\r")[0].split("\n")[0], bytes(buf)

    def describe(self, data: bytes) -> str:
        """'LTRS XXXXX, A XX...': each code received and its pulses."""
        if not self.baudot:
            return repr(data)
        table = table_for(self.config["printer"]["code"])
        names = {LTRS: "LTRS", FIGS: "FIGS", SPACE: "SPACE", 0: "BLANK"}
        out = []
        for b in data:
            code = b & 0x1F
            if code in (CR, LF):
                continue
            out.append(f"{names.get(code) or table[code][0]} {pulses(code)}")
        return ", ".join(out)

    # Steps -------------------------------------------------------------

    def step_model(self) -> None:
        self.say("The model number is on a metal nameplate, often on the base or under the cover.")
        answer = self.ask("Model (e.g. 15, 19, 28, 32), or Enter if unknown:").upper()
        answer = answer.removeprefix("MODEL").strip()
        if answer in ASCII_MODELS:
            raise Abort(f"The Model {answer} is an 8-level ASCII machine (usually 110 baud). This software "
                        "drives 5-level Baudot machines, so calibration stops here to avoid confusion.")
        if not answer:
            self.meta["model"] = "unknown"
            self.record("model", "INFO", "unknown")
            return
        model = f"MODEL {answer}" if answer[:1].isdigit() else answer
        self.meta["model"] = model
        self.set("about", "model", model)
        year = self.number("Year built, if shown (Enter to skip):", 1900, 2100, blank=0)
        if year:
            self.set("about", "year", year)
        self.record("model", "INFO", model)

    def step_speed(self) -> None:
        self.say("Each speed prints two lines. At the wrong speed the machine prints\n"
                 "nonsense or nothing; that is expected and harmless.")
        current = self.config["device"]["baud"]
        speeds = sorted(SPEEDS, key=lambda s: abs(s[1] - current) > 0.5)  # current speed first
        for wpm, baud in speeds:
            self.set("device", "baud", baud)
            while True:
                self.fresh_line()
                self.tty.line("RY" * 20)
                self.tty.line(f"{wpm} WPM THE QUICK BROWN FOX 1234567890")
                answer = self.choose(f"{wpm} WPM: did both lines print cleanly? [y]es [n]o [r]epeat:",
                                     {"y": "y", "n": "n", "r": "r"})
                if answer != "r":
                    break
            if answer == "y":
                self.meta["wpm"] = wpm
                self.record("speed", "PASS", f"{wpm} WPM, {baud} baud")
                return
        self.set("device", "baud", current)
        raise Abort("No speed printed cleanly. Check: the motor is running; loop current is present "
                    "(an open loop makes the machine clatter without printing); the wiring polarity; "
                    "device.port. A machine geared for another speed needs that speed added.")

    def step_unshift(self) -> None:
        q, w, e = self.codes("QWE")
        self.raw([LTRS, FIGS, q, SPACE, w, SPACE, e, LTRS])
        unshift = self.choose("Which printed?  [1] 1 2 3   [2] 1 W E   [3] something else:",
                              {"1": False, "2": True, "3": None})
        if unshift is None:
            self.record("unshift", "FAIL", "unexpected output")
            self.say("Unexpected. Re-run the speed step, or check the machine's shift mechanism.")
            return
        self.set("printer", "unshift_on_space", unshift)
        self.record("unshift", "PASS", "unshifts on space" if unshift else "keeps figures after space")

    def step_typebox(self) -> None:
        letters = self.codes(TYPE_BOX_KEYS, "us")
        self.raw([LTRS, FIGS, *letters, LTRS])

        def shown(variant: str) -> str:
            table = table_for(variant)
            out = []
            for code in letters:
                fig = table[code][1]
                out.append("(bell)" if fig == BELL else "_" if fig is None else fig)
            return " ".join(out)

        self.say(f"[1] US:            {shown('us')}\n"
                 f"[2] International: {shown('ita2')}\n"
                 "    (_ is a blank or a symbol not listed; spaces here are just for reading)")
        variant = self.choose("Which matches the line just printed? [1] [2] [3] neither:",
                              {"1": "us", "2": "ita2", "3": None})
        if variant is None:
            self.record("typebox", "FAIL", "matched neither")
            self.say("Kept printer.code as it is. The figures on this type box may be custom;\n"
                     "run `ttystation diag --tests figures` and compare.")
            return
        self.set("printer", "code", variant)
        self.record("typebox", "PASS", variant)

    def step_width(self) -> None:
        self.say(f"The ruler runs to column {RULER_COLUMNS}. On a narrower carriage the last digits\n"
                 "pile up at the right margin for a moment; that is harmless.")
        tens = "".join(str(i // 10 % 10) if i % 10 == 0 else " " for i in range(1, RULER_COLUMNS + 1))
        units = "".join(str(i % 10) for i in range(1, RULER_COLUMNS + 1))
        saved, self.tty.width = self.tty.width, RULER_COLUMNS + 10  # no automatic line breaks
        try:
            self.tty.start_line()
            self.tty.line(tens.rstrip())
            self.tty.line(units)
        finally:
            self.tty.width = saved
        self.say("Find the last digit on the bottom line that printed in its own place (read the\n"
                 "tens digit above it). If the line wrapped onto a new line, use the last before it.")
        width = self.number("Last clean column (e.g. 72):", 20, RULER_COLUMNS)
        self.set("printer", "width", width)
        self.record("width", "PASS", f"{width} columns")

    def step_crfill(self) -> None:
        width = self.config["printer"]["width"]
        long_line = self.codes(("LONG LINE " * 20)[: max(10, width - 2)].rstrip())
        for fill in range(MAX_FILL + 1):
            # A full-width line, so the carriage has the longest way back, then
            # the test line right after the return: H's first, label after.
            self.tty.link.write(
                bytes([LTRS]) + long_line + bytes([CR, LF]) + bytes([LTRS]) * fill
                + self.codes("HHHHH FILL") + bytes([SPACE, FIGS, code_for(str(fill))[0], LTRS])
                + bytes([CR, LF]) + bytes([LTRS]) * MAX_FILL)
        self.tty.tx.reset()
        self.tty.column = 0
        answer = self.choose("Lowest FILL number whose line starts with five clean H's at the left\n"
                             "margin (none smeared, missing or printed mid-way)? [0-3], or [n]one:",
                             {str(n): n for n in range(MAX_FILL + 1)} | {"n": None})
        if answer is None:
            self.set("printer", "cr_fill", MAX_FILL)
            self.record("crfill", "FAIL", "no fill was enough")
            self.say(f"Set to {MAX_FILL}, the most this test tries. The carriage returns slowly; the\n"
                     "carriage return mechanism (dashpot) may need adjustment.")
            return
        fill = max(1, answer)  # one spare code costs little and also restores letters shift
        self.set("printer", "cr_fill", fill)
        self.record("crfill", "PASS", f"clean from {answer}, using {fill}")

    def step_keyboard(self) -> None:
        link = self.tty.link
        if not self.sim:
            link.discard_input()
            self.tty.link.write(bytes([LTRS]) + self.codes("RYRY") + bytes([CR, LF, LTRS]))
            self.tty.tx.reset()
            self.tty.column = 0
            heard = link.read(1.0) if self.baudot else b""
            if heard and self.codes("RYRY") in bytes(b & 0x1F for b in heard):
                self.say("Note: the computer hears its own output (single loop). This is normal;\n"
                         "the station ignores it when waiting for typing.")
                self.record("keyboard", "INFO", "loop echo present")
            link.discard_input()

        self.say("Now use the Teletype keyboard.")
        got = self.read_keys_prompt("Press A, then CAR RET.")
        if got is None:
            self.keyboard_works = False
            self.record("keyboard", "FAIL", "no keys received")
            self.say("Nothing arrived. Visitors cannot use the menu until the keyboard reaches the\n"
                     "computer: check the interface's receive side and the keyboard's wiring.")
            return
        self.keyboard_works = True
        text, data = got
        self.say(f"Received {text!r}   codes: {self.describe(data)}")
        if text != "A":
            self.record("keyboard", "FAIL", f"pressed A, received {text!r}")
            self.say("Expected A. A different letter usually means the speed is wrong, or the\n"
                     "keyboard's contacts or the machine's range need adjusting.")
        printed = self.choose("Did the A print on the paper as you typed it? [y]es [n]o:", {"y": True, "n": False})
        self.set("device", "echo_input", not printed)

        got = self.read_keys_prompt("Press FIGS, then the key with 5 on it (T), then LTRS and CAR RET.")
        if got is not None:
            self.say(f"Received {got[0]!r}" + ("" if got[0] == "5" else "  (expected 5: check the FIGS key)"))
            self.record("keyboard", "PASS" if got[0] == "5" else "FAIL", f"figures: {got[0]!r}")

        got = self.read_keys_prompt("Type E repeatedly until the carriage stops at the right margin,\n"
                                    "then press CAR RET.", timeout=self.key_timeout * 2)
        if got is not None:
            typed = len(got[0])
            width = self.config["printer"]["width"]
            self.say(f"You typed {typed} characters; the measured printing width is {width}.")
            self.record("keyboard", "INFO", f"typed row {typed}, width {width}")
            if abs(typed - width) > 2 and 20 <= typed <= RULER_COLUMNS:
                if self.choose(f"Use {typed} as the width instead? [y]es [n]o:", {"y": True, "n": False}):
                    self.set("printer", "width", typed)

    def read_keys_prompt(self, prompt: str, timeout: float | None = None):
        self.say(f"{prompt}  (waiting up to {int(timeout or self.key_timeout)} s)")
        self.tty.link.discard_input()
        return self.read_keys(timeout)

    def step_break(self) -> None:
        if self.sim:
            self.say("Skipped in the simulator (it has no BREAK key).")
            self.record("break", "SKIP", "simulator")
            return
        if self.choose("Ready to test BREAK? [y]es, or [s]kip:", {"y": True, "s": False}) is False:
            self.record("break", "SKIP", "skipped")
            return
        self.tty.link.discard_input()
        self.say(f"Press and release BREAK on the Teletype now ({int(self.break_wait)} s).")
        deadline = time.monotonic() + self.break_wait
        seen = False
        while time.monotonic() < deadline and not seen:
            seen = self.tty.link.break_received()
            time.sleep(0.1)
        time.sleep(0.5)
        self.tty.link.discard_input()
        self.fresh_line()
        self.set("device", "stop_on_break", seen)
        if seen:
            self.say("BREAK seen. As on the old networks, BREAK now interrupts the station:\n"
                     "it stops any printout or question and goes back to the menu.")
        else:
            self.say("BREAK not seen. CAR RET will stop the news instead, and Ctrl+C on the\n"
                     "laptop stops any printout.")
        self.record("break", "PASS" if seen else "INFO", "detected" if seen else "not detected")

    def step_feed(self) -> None:
        self.tty.start_line()
        self.tty.line("TEAR-OFF TEST")
        for n in range(1, FEED_TEST_LINES + 1):
            self.tty.line(f"LINE {n}")
        above = self.number("Lowest LINE number fully above the tear bar (0 if none):", 0, FEED_TEST_LINES)
        feed = FEED_TEST_LINES - above + 1 if above else FEED_TEST_LINES + 2
        for section in ("banner", "baudot", "photo"):
            self.set(section, "feed_lines", feed)
        self.record("feed", "PASS", f"{feed} lines")

    # Running -----------------------------------------------------------

    def run(self, names: list[str], safety: bool = True) -> bool:
        """Run the steps. Returns True if settings were saved. safety=False
        skips the checklist when the caller (setup) has already shown it."""
        if safety:
            self.say(SAFETY)
        if self.sim:
            self.say("\nSimulator: nothing is measured. Use this to see how calibration goes.")
        if safety and not self.choose("Ready? [y]es [n]o:", {"y": True, "n": False}):
            return False
        try:
            for name in names:
                step = STEPS[name]
                self.say(f"\n--- {step.title}: {step.purpose}")
                if step.baudot_only and not self.baudot:
                    self.say("Skipped: the converter box handles this (device.protocol is ascii).")
                    self.record(name, "SKIP", "ascii converter")
                    continue
                getattr(self, f"step_{name}")()
        except Abort as exc:
            self.say(f"\nCALIBRATION STOPPED: {exc}")
            self.record("calibrate", "STOPPED", str(exc))
            self.write_log()
            return False
        return self.finish(names)

    def summary(self) -> list[str]:
        rows = []
        for (section, key), value in self.changes.items():
            old = self.original.get(section, {}).get(key)
            mark = "" if old == value else "   (changed)"
            rows.append(f"  {section}.{key:<18} {old!r} -> {value!r}{mark}")
        return rows

    def finish(self, names: list[str]) -> bool:
        self.write_log()
        if self.keyboard_works is False:
            self.say("\nWARNING: the keyboard did not reach the computer. The menu needs it.")
        if not self.changes:
            self.say("\nNo settings to save.")
            return False
        self.say("\nResults:\n" + "\n".join(self.summary()))
        if self.sim:
            self.say("(Simulator results describe no real machine.)")
        if not self.choose(f"Save to {self.path}? [y]es [n]o:", {"y": True, "n": False}):
            self.say("Not saved.")
            return False
        self.save(names)
        self.confirm()
        self.say(f"Saved. The station now uses these settings. Undo by deleting {self.path}.")
        return True

    def save(self, names: list[str]) -> None:
        sections: dict[str, dict] = {}
        if self.path.is_file():  # a partial run keeps earlier results
            import tomllib
            with open(self.path, "rb") as fh:
                sections = tomllib.load(fh)
        meta = sections.setdefault("calibration", {})
        dev = self.config["device"]
        meta.update(date=datetime.now().isoformat(timespec="minutes"),
                    mode="sim" if self.sim else dev["mode"], port="" if self.sim else dev["port"])
        meta.update(self.meta)
        meta["steps"] = sorted(set(meta.get("steps", [])) | set(names))
        for (section, key), value in self.changes.items():
            sections.setdefault(section, {})[key] = value
        self.path.write_text(render_toml(sections))

    def confirm(self) -> None:
        """Print a short record on the paper with the new settings."""
        cfg, tty = self.config, self.tty
        tty.start_line()
        tty.rule()
        tty.line(f"CALIBRATED {stamp()}")
        model = self.meta.get("model") or cfg["about"].get("model") or "MODEL UNKNOWN"
        wpm = self.meta.get("wpm") or next((w for w, b in SPEEDS if abs(b - cfg["device"]["baud"]) < 0.5), "?")
        tty.line(f"{model.upper()}, {wpm} WPM, {cfg['printer']['code'].upper()} TYPE BOX")
        tty.line(f"{cfg['printer']['width']} COLUMNS, CR FILL {cfg['printer']['cr_fill']}")
        tty.line("THE QUICK BROWN FOX JUMPED OVER THE LAZY DOG'S BACK 1234567890")
        tty.rule()
        tty.newline(cfg["banner"]["feed_lines"])

    def write_log(self) -> None:
        path = Path(self.config["station"]["log_dir"]) / "maintenance_log.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        new_file = not path.exists()
        where = "sim" if self.sim else f"serial {self.config['device']['port']}"
        with open(path, "a", newline="") as fh:
            writer = csv.writer(fh)
            if new_file:
                writer.writerow(["timestamp", "test", "result", "notes", "link"])
            now = datetime.now().isoformat(timespec="seconds")
            for step, result, notes in self.log:
                writer.writerow([now, f"calibrate:{step}", result, notes, where])
