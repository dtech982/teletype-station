"""The Teletype as the rest of the program sees it, plus the links that carry
its codes: a console simulator and a real serial port."""

from __future__ import annotations

import sys
import textwrap
import threading
import time
from collections import deque
from contextlib import contextmanager
from typing import Callable, Protocol

from .text import sanitize

# A Model 15 at 60 WPM: 7.42 signal units per character at 45.45 baud.
CHAR_TIME = 7.42 / 45.45

# Codes sent between checks for a stop request: about one second of printing,
# so a stop takes effect within a second.
STOP_CHUNK = 6

# When the bell rings, and how many times (0 = never). See Teletype.ring.
BELL_DEFAULTS = {
    "enabled": True,
    "win": 1,           # the visitor won a game
    "received": 1,      # something arrived for the visitor, e.g. their photo
    "done": 2,          # a keepsake finished printing: tear it off
    "attention": 1,     # the visitor must act, or the machine waits after a long printout
    "long_seconds": 60, # printing this long, then waiting for the visitor, rings once
}
BELL_GAP = 0.4          # seconds between rings, so each one is heard


# The reason given when a visitor stops a printout by typing (see stop_on_key).
KEY_STOP = "a key pressed on the Teletype"
ECHO_SETTLE = 2.0  # seconds after stop_on_key starts in which a late echo is expected


class PrintStopped(Exception):
    """Raised out of Teletype.write when a stop was requested."""

    def __init__(self, reason: str = "stop requested"):
        super().__init__(reason)
        self.reason = reason


class StopSwitch:
    """A stop request that any thread may set: the web server's stop button,
    or the station itself. The Teletype checks it between chunks of output."""

    def __init__(self):
        self._event = threading.Event()
        self.reason = ""

    def request(self, reason: str) -> None:
        self.reason = reason
        self._event.set()

    def clear(self) -> None:
        self._event.clear()
        self.reason = ""

    @property
    def requested(self) -> bool:
        return self._event.is_set()


class Codec(Protocol):
    charset: frozenset[str]
    def encode(self, text: str) -> bytes: ...
    def newline(self, fill: int = 1) -> bytes: ...
    def decode(self, data: bytes) -> str: ...
    def reset(self) -> None: ...


class Link(Protocol):
    echoes_input: bool  # True when the link itself moves to a new line after input
    def write(self, data: bytes) -> None: ...
    def read(self, timeout: float) -> bytes: ...
    def discard_input(self) -> None: ...
    def discard_output(self) -> None: ...
    def break_received(self) -> bool: ...
    def read_waiting(self) -> bytes: ...  # whatever has arrived, without waiting
    def close(self) -> None: ...


class ConsoleLink:
    """Simulates the machine in a terminal window.

    Output is decoded from the same codes the real machine would get, so what
    you see is what it would print, at roughly the same speed.
    """

    echoes_input = True

    def __init__(self, codec_factory: Callable[[], Codec], speed: float = 1.0,
                 stream=None, input_fn: Callable[[], str] = input):
        self._display = codec_factory()
        self._keyboard = codec_factory()
        self._delay = CHAR_TIME / speed if speed > 0 else 0.0
        self._stream = stream or sys.stdout
        self._input = input_fn

    def write(self, data: bytes) -> None:
        for byte in data:
            text = self._display.decode(bytes([byte]))
            if text:
                self._stream.write(text)
                self._stream.flush()
            if self._delay:
                time.sleep(self._delay)

    def read(self, timeout: float) -> bytes:
        line = sanitize(self._input(), self._keyboard.charset)
        return self._keyboard.encode(line) + self._keyboard.encode("\r")

    def discard_input(self) -> None:
        pass

    def discard_output(self) -> None:
        pass

    def break_received(self) -> bool:
        return False  # the console keyboard cannot be read while printing

    def read_waiting(self) -> bytes:
        """A line typed on the laptop while printing (RETURN ends it). Only for
        a real terminal: piped input is meant for later prompts."""
        try:
            if not sys.stdin.isatty():
                return b""
            if sys.platform == "win32":
                import msvcrt
                if not msvcrt.kbhit():
                    return b""
                while msvcrt.kbhit():
                    msvcrt.getwch()
                return self._keyboard.encode("\r")
            import select
            if not select.select([sys.stdin], [], [], 0)[0]:
                return b""
            sys.stdin.readline()
            return self._keyboard.encode("\r")
        except (OSError, ValueError):
            return b""

    def close(self) -> None:
        self._stream.write("\n")
        self._stream.flush()


class SerialLink:
    """A converter box that shows up as a USB serial port."""

    echoes_input = False

    def __init__(self, port: str, baud: float, data_bits: int = 5, stop_bits: float = 1.5):
        try:
            import serial
        except ImportError as exc:
            raise SystemExit("pyserial is not installed: pip install pyserial") from exc
        if not port:
            raise SystemExit("No serial port set. Run 'ttystation ports' and set device.port in config.toml")
        bytesize = {5: serial.FIVEBITS, 6: serial.SIXBITS, 7: serial.SEVENBITS, 8: serial.EIGHTBITS}[data_bits]
        stopbits = {1: serial.STOPBITS_ONE, 1.5: serial.STOPBITS_ONE_POINT_FIVE, 2: serial.STOPBITS_TWO}[stop_bits]
        # pyserial takes whole numbers; 45 instead of 45.45 is 1% off, which
        # the machine tolerates.
        # serial_for_url also accepts test ports such as "loop://".
        try:
            self._ser = serial.serial_for_url(port, baudrate=int(round(baud)), bytesize=bytesize,
                                              parity=serial.PARITY_NONE, stopbits=stopbits, timeout=0.25)
        except serial.SerialException as exc:
            from .ports import port_problem
            raise SystemExit(port_problem(port, baud) or f"Could not open {port}: {exc}") from None

    def write(self, data: bytes) -> None:
        self._ser.write(data)
        self._ser.flush()  # wait until sent, so timing and prompts line up

    def read(self, timeout: float) -> bytes:
        self._ser.timeout = timeout
        first = self._ser.read(1)
        if not first:
            return b""
        return first + self._ser.read(self._ser.in_waiting)

    def discard_input(self) -> None:
        self._ser.reset_input_buffer()

    def discard_output(self) -> None:
        self._ser.reset_output_buffer()

    def break_received(self) -> bool:
        """True if the BREAK key was pressed. BREAK opens the loop, which the
        port reads as all-space characters (code 0) with framing errors."""
        waiting = self._ser.in_waiting
        return bool(waiting) and 0 in self._ser.read(waiting)

    def read_waiting(self) -> bytes:
        waiting = self._ser.in_waiting
        return self._ser.read(waiting) if waiting else b""

    def close(self) -> None:
        self._ser.close()


class Teletype:
    """Prints text and reads typed lines, keeping track of the carriage."""

    def __init__(self, link: Link, codec_factory: Callable[[], Codec], width: int = 72,
                 cr_fill: int = 1, echo_input: bool = False, stop_on_break: bool = False,
                 bell: dict | None = None):
        self.link = link
        self.tx = codec_factory()
        self.rx = codec_factory()
        self.width = width
        self.cr_fill = cr_fill
        self.echo_input = echo_input
        self.stop_on_break = stop_on_break
        self.column = 0
        self.stop = StopSwitch()
        self.bell_settings = {**BELL_DEFAULTS, **(bell or {})}
        self._stop_on_key = False
        self._echo: deque[int] = deque(maxlen=3 * STOP_CHUNK)  # sent codes that may come back
        self._resync_until = 0.0
        self.quiet_codes = 0  # codes printed since the last bell or keyboard input

    @property
    def charset(self) -> frozenset[str]:
        return self.tx.charset

    # Output ------------------------------------------------------------

    def write(self, text: str) -> int:
        """Print text. Lines longer than the platen are broken. Returns the
        number of codes sent."""
        buf = bytearray()
        for ch in sanitize(text, self.charset):
            if ch == "\n":
                buf += self.tx.newline(self.cr_fill)
                self.column = 0
            elif ch == "\r":
                buf += self.tx.encode("\r")
                self.column = 0
            elif ch == "\a":
                buf += self.tx.encode(ch)
            else:
                if self.column >= self.width:
                    buf += self.tx.newline(self.cr_fill)
                    self.column = 0
                buf += self.tx.encode(ch)
                self.column += 1
        self.quiet_codes += len(buf)
        self._send(bytes(buf))
        return len(buf)

    def _send(self, data: bytes) -> None:
        """Send in small chunks, checking for a stop request before each."""
        for start in range(0, len(data), STOP_CHUNK):
            self.check_stop()
            chunk = data[start:start + STOP_CHUNK]
            self.link.write(chunk)
            self._echo.extend(chunk)  # always: an echo can arrive after stop_on_key begins

    def check_stop(self) -> None:
        """Raise PrintStopped if a stop was requested. Programs that wait for
        something other than the keyboard call this while they wait."""
        if self.stop_on_break and not self.stop.requested and self.link.break_received():
            self.stop.request("BREAK key on the Teletype")
        if self._stop_on_key and not self.stop.requested and self._key_pressed():
            self.stop.request(KEY_STOP)
        if self.stop.requested:
            raise PrintStopped(self.stop.reason)

    @contextmanager
    def stop_on_key(self):
        """While inside, any key typed on the Teletype stops the printout
        (PrintStopped with reason KEY_STOP). For long broadcasts a visitor
        may want to cut short."""
        self.link.discard_input()
        # The echo of what was printed just before may still be on its way;
        # for a moment, skip anything that matches recent output.
        self._resync_until = time.monotonic() + ECHO_SETTLE
        self._stop_on_key = True
        try:
            yield
        finally:
            self._stop_on_key = False

    def _key_pressed(self) -> bool:
        """True if something other than our own output arrived. On a single
        current loop the computer hears what it sends, in order; those codes
        are skipped. A key pressed while the machine prints garbles that
        character, which then does not match, so it still counts."""
        read = getattr(self.link, "read_waiting", None)
        data = read() if read else b""
        settling = time.monotonic() < self._resync_until
        for byte in data:
            code = byte & 0x1F
            if self._echo and code == self._echo[0] & 0x1F:
                self._echo.popleft()
                continue
            if settling and code in (c & 0x1F for c in self._echo):
                while self._echo and self._echo.popleft() & 0x1F != code:
                    pass  # part of the echo arrived before we listened
                continue
            return True
        return False

    def recover(self, message: str | None = "--- PRINTING STOPPED ---") -> None:
        """After a stop: drop unsent output, return the carriage, shift to
        letters, and print a notice so the paper shows where it stopped."""
        self.stop.clear()
        self.quiet_codes = 0  # someone stopped it, so someone is here: no bell needed
        try:
            self.link.discard_output()
        except Exception:
            pass
        self.tx.reset()  # shift state unknown: the next letter sends LTRS
        self.column = 1  # force a fresh line even if we think we are at the margin
        self.start_line()
        if message:
            self.line(message)

    def line(self, text: str = "") -> None:
        self.write(text + "\n")

    def newline(self, count: int = 1) -> None:
        self.write("\n" * count)

    def start_line(self) -> None:
        """Move to a fresh line unless already at the left margin."""
        if self.column:
            self.newline()

    def paragraph(self, text: str, indent: str = "", subsequent_indent: str | None = None) -> None:
        """Word-wrap text to the platen width."""
        self.start_line()
        clean = sanitize(text, self.charset)
        sub = indent if subsequent_indent is None else subsequent_indent
        for row in textwrap.wrap(clean, self.width, initial_indent=indent, subsequent_indent=sub) or [""]:
            self.line(row)

    def rule(self, char: str = "-") -> None:
        self.start_line()
        self.line(char * self.width)

    def bell(self, times: int = 1) -> None:
        """Ring unconditionally (bell tests). Programs use ring()."""
        for i in range(times):
            if i:
                time.sleep(BELL_GAP)
            self.write("\a")
        self.quiet_codes = 0

    def ring(self, event: str) -> bool:
        """Ring for an event, as many times as [bell] says: 'win', 'received',
        'done' or 'attention'. Short printouts, such as the menu, never ring:
        the bell is for moments the visitor should look up. Returns True if
        it rang."""
        settings = self.bell_settings
        times = int(settings.get(event, 0)) if settings["enabled"] else 0
        if times <= 0:
            return False
        self.bell(times)
        return True

    def ring_if_long(self) -> bool:
        """Before waiting for the visitor: ring once if the machine has been
        printing for a long time without a bell, so they know it is their
        turn. A bell that already rang (e.g. 'done') counts."""
        if self.quiet_codes * CHAR_TIME < self.bell_settings["long_seconds"]:
            return False
        return self.ring("attention")

    # Input -------------------------------------------------------------

    def read_line(self, prompt: str | None = None, timeout: float | None = None) -> str | None:
        """Wait for a line ending in CAR RET. Returns None on timeout.

        On a single current loop the keyboard prints its own characters, so
        nothing is echoed unless device.echo_input is set.
        """
        self.ring_if_long()
        if prompt:
            self.write(prompt)
        self.link.discard_input()  # drop stray keys and any loop echo of our own output
        chars: list[str] = []
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            wait = 0.25
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._end_input()
                    return None
                wait = min(wait, remaining)
            data = self.link.read(wait)
            if not data:
                continue
            for ch in self.rx.decode(data):
                if ch in "\r\n":
                    if ch == "\n" and not chars:
                        continue
                    self.quiet_codes = 0
                    self._end_input()
                    return "".join(chars).strip()
                if ch == "\a":
                    continue
                chars.append(ch)
                if self.echo_input:
                    self.write(ch)
                elif not self.link.echoes_input:
                    self.column += 1

    def _end_input(self) -> None:
        if self.link.echoes_input:
            self.column = 0
        else:
            self.newline()  # the visitor's CAR RET returned the carriage; add the line feed

    def close(self) -> None:
        self.link.close()
