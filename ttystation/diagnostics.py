"""Maintenance tests. Patterns print on the Teletype; questions for the
operator appear on the laptop, so a misbehaving machine can still be tested.
Results are appended to logs/maintenance_log.csv."""

from __future__ import annotations

import csv
import difflib
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from .baudot import printable_figures
from .terminal import CHAR_TIME, PrintStopped, Teletype

FOX = "THE QUICK BROWN FOX JUMPED OVER THE LAZY DOG'S BACK 1234567890"

Outcome = tuple[str, str] | None  # (result, notes); None means ask the operator


def _ryry(tty: Teletype, ctx: dict) -> Outcome:
    for _ in range(4):
        tty.line(("RY" * tty.width)[: tty.width])
    return None


def _fox(tty: Teletype, ctx: dict) -> Outcome:
    for _ in range(3):
        tty.line(FOX)
    return None


def _letters(tty: Teletype, ctx: dict) -> Outcome:
    tty.line("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    return None


def _figures(tty: Teletype, ctx: dict) -> Outcome:
    tty.line(" ".join(printable_figures(ctx["code"])))
    return None


def _shift(tty: Teletype, ctx: dict) -> Outcome:
    letters, digits = "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "1234567890"
    pairs = "".join(letters[i] + digits[i % 10] for i in range(26))
    tty.line(pairs)
    tty.line(pairs)
    return None


def _carriage(tty: Teletype, ctx: dict) -> Outcome:
    ruler = ("1234567890" * 10)[: tty.width]
    tty.line(ruler)
    for _ in range(3):
        tty.line("X" + " " * (tty.width - 2) + "X")
    tty.line(ruler)
    return None


def _linefeed(tty: Teletype, ctx: dict) -> Outcome:
    for i in range(1, 6):
        tty.line(f"LINE {i}")
    return None


def _bell(tty: Teletype, ctx: dict) -> Outcome:
    tty.line("BELL TEST, THREE RINGS:")
    for _ in range(3):
        tty.bell()
        tty.write("   ")
    tty.newline()
    return None


def _keyboard(tty: Teletype, ctx: dict) -> Outcome:
    tty.line("KEYBOARD TEST. TYPE THE LINE BELOW, THEN CAR RET:")
    tty.line(FOX)
    got = tty.read_line(timeout=ctx["keyboard_timeout"])
    if got is None:
        return "FAIL", "no input received before timeout"
    if got == FOX:
        return "PASS", "typed line matched"
    diffs = []
    matcher = difflib.SequenceMatcher(None, FOX, got)
    for op, a1, a2, b1, b2 in matcher.get_opcodes():
        if op != "equal":
            diffs.append(f"{op} col {a1 + 1}: expected {FOX[a1:a2]!r} got {got[b1:b2]!r}")
    return "FAIL", f"{matcher.ratio():.0%} match; " + "; ".join(diffs[:6])


def _timing(tty: Teletype, ctx: dict) -> Outcome:
    start = time.monotonic()
    codes = tty.write("RY" * 30)
    elapsed = time.monotonic() - start
    tty.newline()
    if elapsed < 0.05:
        return "INFO", f"{codes} codes sent instantly (simulator fast mode)"
    rate = codes / elapsed
    target = 1 / CHAR_TIME
    return "INFO", (f"{codes} codes in {elapsed:.2f}s = {rate:.2f} char/s "
                    f"(60 WPM is {target:.2f}). USB buffering can make this read high.")


@dataclass
class Test:
    title: str
    purpose: str
    func: Callable[[Teletype, dict], Outcome]
    needs_operator: bool = False


TESTS: dict[str, Test] = {
    "ryry": Test("RYRY PATTERN", "R and Y are opposite bit patterns. Check every character is clean; use for selector range adjustment.", _ryry),
    "fox": Test("QUICK BROWN FOX", "Every letter plus digits.", _fox),
    "letters": Test("ALPHABET", "A to Z in letters shift.", _letters),
    "figures": Test("FIGURES", "Every figures-shift character on this type box.", _figures),
    "shift": Test("SHIFT STRESS", "Alternates letters and figures on every character.", _shift),
    "carriage": Test("CARRIAGE TRAVEL", "Full-width lines; X marks at both margins should line up.", _carriage),
    "linefeed": Test("LINE FEED", "Five short lines with even spacing, each starting at the left margin.", _linefeed),
    "bell": Test("BELL", "Bell should ring three times.", _bell),
    "keyboard": Test("KEYBOARD", "Operator types a test line on the Teletype; it is compared to the original.", _keyboard, needs_operator=True),
    "timing": Test("SPEED", "Measures characters per second through the link.", _timing),
}


def _log_path(config: dict) -> Path:
    path = Path(config["station"]["log_dir"]) / "maintenance_log.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def run_diagnostics(tty: Teletype, config: dict, names: list[str], ask: bool = True,
                    operator_input: Callable[[str], str] = input) -> list[tuple[str, str, str]]:
    ctx = {"code": config["printer"]["code"], "keyboard_timeout": 180}
    dev = config["device"]
    where = "sim" if type(tty.link).__name__ == "ConsoleLink" else f"serial {dev['port']}"
    results = []
    path = _log_path(config)
    new_file = not path.exists()
    with open(path, "a", newline="") as fh:
        writer = csv.writer(fh)
        if new_file:
            writer.writerow(["timestamp", "test", "result", "notes", "link"])
        for name in names:
            test = TESTS[name]
            if test.needs_operator and not ask:
                results.append((name, "SKIP", "needs an operator"))
                continue
            print(f"\n[operator] {test.title}: {test.purpose}")
            tty.start_line()
            tty.line(f"TEST: {test.title}")
            tty.stop.clear()
            try:
                outcome = test.func(tty, ctx)
            except (PrintStopped, KeyboardInterrupt) as exc:
                reason = exc.reason if isinstance(exc, PrintStopped) else "operator pressed Ctrl+C"
                tty.recover()
                print(f"\n[operator] STOPPED: {reason}. Remaining tests not run.")
                writer.writerow([datetime.now().isoformat(timespec="seconds"), name, "STOPPED", reason, where])
                fh.flush()
                results.append((name, "STOPPED", reason))
                break
            if outcome is None:
                if ask:
                    answer = operator_input("[operator] printed correctly? (y/n/s=skip) ").strip().lower()
                    result = {"y": "PASS", "n": "FAIL", "s": "SKIP"}.get(answer[:1], "SKIP")
                    notes = operator_input("[operator] notes (optional): ").strip() if result == "FAIL" else ""
                else:
                    result, notes = "PRINTED", ""
            else:
                result, notes = outcome
                print(f"[operator] {result}: {notes}")
            writer.writerow([datetime.now().isoformat(timespec="seconds"), name, result, notes, where])
            fh.flush()
            results.append((name, result, notes))
    tty.start_line()
    tty.line("END OF TESTS")
    print("\n[operator] summary")
    for name, result, notes in results:
        print(f"  {name:<10} {result:<8} {notes}")
    print(f"[operator] logged to {path}")
    return results
