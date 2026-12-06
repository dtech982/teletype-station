"""Pairing codes and print jobs for "print your photo".

The Teletype prints a short code, the visitor types it into the web page, and
the page sends the picture as text. A code is only good while the photo
program is waiting for it, expires after a set time, and works once. Only
text arrives here: the image never leaves the visitor's browser.

Everything is in memory and thread-safe: the web server calls submit() and
stop() from its own thread while the station waits in wait().
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from .baudot import BaudotCodec
from .terminal import CHAR_TIME

# No O/0, I/1 or L: a visitor copying the code off the paper cannot confuse them.
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 4

# How long finished tickets stay around so the page can show the outcome.
KEEP_FINISHED = 600.0

# Hard ceilings, whatever a station's settings or an operator's override ask
# for: an antique machine printing much longer than this runs hot and wears.
MAX_PRINT_MINUTES = 30
MAX_LINES = 400


class JobError(Exception):
    """A rejected job or request. status is the HTTP status to answer with."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass
class Limits:
    max_cols: int = 72
    max_lines: int = 80
    max_seconds: float = 600.0
    variant: str = "us"
    cr_fill: int = 1

    def __post_init__(self) -> None:
        self.max_seconds = min(float(self.max_seconds), MAX_PRINT_MINUTES * 60.0)
        self.max_lines = min(int(self.max_lines), MAX_LINES)

    def charset(self) -> frozenset[str]:
        """Characters a job may contain: everything printable except control codes."""
        return BaudotCodec(self.variant).charset - {"\a", "\r", "\n"}


def page_info(limits: Limits) -> dict:
    """What the web page needs to match the station: GET /api/info."""
    return {
        "charset": "".join(sorted(limits.charset())),
        "max_cols": limits.max_cols,
        "max_lines": limits.max_lines,
        "max_seconds": limits.max_seconds,
        "variant": limits.variant,
        "cr_fill": limits.cr_fill,
        "chars_per_second": 1 / CHAR_TIME,
        "code_alphabet": CODE_ALPHABET,
        "code_length": CODE_LENGTH,
    }


def generate_code(taken: set[str] | frozenset[str] = frozenset()) -> str:
    while True:
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
        if code not in taken:
            return code


def print_codes(lines: list[str], variant: str = "us", cr_fill: int = 1) -> int:
    """Codes the machine receives for these lines, shift codes included."""
    codec = BaudotCodec(variant)
    return sum(len(codec.encode(line)) + len(codec.newline(cr_fill)) for line in lines)


def validate_art(text: object, limits: Limits) -> list[str]:
    """Check art text from the web page. Returns its lines, trailing spaces
    and blank lines at either end removed, or raises JobError (400)."""
    if not isinstance(text, str):
        raise JobError(400, "The picture must be sent as text.")
    allowed = limits.charset()
    lines = [line.rstrip(" ") for line in text.split("\n")]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    if not lines:
        raise JobError(400, "The picture is empty.")
    if len(lines) > limits.max_lines:
        raise JobError(400, f"The picture has {len(lines)} lines; the most is {limits.max_lines}.")
    for number, line in enumerate(lines, 1):
        if len(line) > limits.max_cols:
            raise JobError(400, f"Line {number} is {len(line)} characters wide; "
                                f"the Teletype prints at most {limits.max_cols}.")
        bad = next((c for c in line if c not in allowed), None)
        if bad is not None:
            raise JobError(400, f"Line {number} has {bad!r}, which the Teletype cannot print.")
    seconds = print_codes(lines, limits.variant, limits.cr_fill) * CHAR_TIME
    if seconds > limits.max_seconds:
        raise JobError(400, f"That would take {seconds / 60:.1f} minutes to print; "
                            f"the most is {limits.max_seconds / 60:.0f}. Choose a smaller size.")
    return lines


@dataclass
class Ticket:
    code: str
    expires: float
    state: str = "waiting"  # waiting, ready, printing, done, stopped, cancelled, expired
    lines: list[str] = field(default_factory=list)
    limits: Limits | None = None  # this code's own limits (an operator's long print)
    finished_at: float = 0.0
    event: threading.Event = field(default_factory=threading.Event)


class JobBoard:
    def __init__(self, limits: Limits | None = None, clock: Callable[[], float] = time.monotonic):
        self.limits = limits or Limits()
        self.clock = clock
        self._lock = threading.Lock()
        self._tickets: dict[str, Ticket] = {}
        # Set by the station: called with a reason to stop the printout in progress.
        self.stop_printing: Callable[[str], None] | None = None

    # Station side -------------------------------------------------------

    def issue(self, ttl: float, limits: Limits | None = None) -> str:
        """A new code, good for ttl seconds, with its own limits if given."""
        with self._lock:
            self._purge()
            active = {c for c, t in self._tickets.items()}
            code = generate_code(active)
            self._tickets[code] = Ticket(code, self.clock() + ttl, limits=limits)
            return code

    def limits_for(self, code: object) -> Limits:
        """The limits a code allows, for the page to show the right sizes."""
        code = self._normalize(code)
        with self._lock:
            return self._live(code).limits or self.limits

    def wait(self, code: str, check: Callable[[], None] = lambda: None,
             poll: float = 0.5) -> tuple[str, list[str]]:
        """Wait for the job. Returns (outcome, lines), outcome one of
        'job', 'cancelled', 'expired'. check() runs between polls and may raise
        (the Teletype's stop check)."""
        while True:
            check()
            with self._lock:
                ticket = self._tickets[code]
                if ticket.state == "ready":
                    return "job", ticket.lines
                if ticket.state == "cancelled":
                    return "cancelled", []
                if self.clock() >= ticket.expires:
                    self._finish(ticket, "expired")
                    return "expired", []
                event = ticket.event
            event.wait(poll)

    def start_printing(self, code: str) -> None:
        with self._lock:
            self._tickets[code].state = "printing"

    def finish(self, code: str, state: str) -> None:
        """Mark a ticket done, stopped or cancelled. The code cannot be used again."""
        with self._lock:
            ticket = self._tickets.get(code)
            if ticket and ticket.state not in ("done", "stopped", "cancelled", "expired"):
                self._finish(ticket, state)

    # Web side -----------------------------------------------------------

    def submit(self, code: object, text: object) -> float:
        """Accept a job for a waiting code. Returns the estimated print time in
        seconds. Raises JobError for a bad code or bad art."""
        code = self._normalize(code)
        limits = self.limits_for(code)
        lines = validate_art(text, limits)
        with self._lock:
            ticket = self._live(code)
            if ticket.state != "waiting":
                raise JobError(409, "That code has already been used.")
            ticket.lines = lines
            ticket.state = "ready"
            ticket.event.set()
        return print_codes(lines, limits.variant, limits.cr_fill) * CHAR_TIME

    def stop(self, code: object) -> str:
        """The visitor's stop button. Cancels a wait, or stops a printout.
        Returns the new state."""
        code = self._normalize(code)
        with self._lock:
            ticket = self._tickets.get(code)
            if ticket is None:
                raise JobError(404, "Code not recognized.")
            if ticket.state in ("waiting", "ready"):
                self._finish(ticket, "cancelled")
                return "cancelled"
            if ticket.state == "printing":
                stop = self.stop_printing
            else:
                return ticket.state  # already finished: nothing to stop
        if stop:
            stop(f"stop button on the photo page (code {code})")
        return "stopping"

    def status(self, code: object) -> str:
        code = self._normalize(code)
        with self._lock:
            ticket = self._tickets.get(code)
            if ticket is None:
                raise JobError(404, "Code not recognized.")
            if ticket.state == "waiting" and self.clock() >= ticket.expires:
                return "expired"
            return ticket.state

    # Internals ----------------------------------------------------------

    @staticmethod
    def _normalize(code: object) -> str:
        if not isinstance(code, str):
            raise JobError(404, "Code not recognized.")
        return code.strip().upper()

    def _live(self, code: str) -> Ticket:
        ticket = self._tickets.get(code)
        if ticket is None:
            raise JobError(404, "Code not recognized. Check the code printed on the Teletype.")
        if ticket.state == "waiting" and self.clock() >= ticket.expires:
            self._finish(ticket, "expired")
        if ticket.state in ("expired", "cancelled"):
            raise JobError(404, "That code has expired. Press P on the Teletype for a new one.")
        return ticket

    def _finish(self, ticket: Ticket, state: str) -> None:
        ticket.state = state
        ticket.finished_at = self.clock()
        ticket.event.set()

    def _purge(self) -> None:
        now = self.clock()
        for code in [c for c, t in self._tickets.items()
                     if t.finished_at and now - t.finished_at > KEEP_FINISHED]:
            del self._tickets[code]
