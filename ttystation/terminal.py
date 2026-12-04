"""The Teletype as the rest of the program sees it, plus the links that carry
its codes: a console simulator and a real serial port."""

from __future__ import annotations

import sys
import textwrap
import time
from typing import Callable, Protocol

from .text import sanitize

# A Model 15 at 60 WPM: 7.42 signal units per character at 45.45 baud.
CHAR_TIME = 7.42 / 45.45


class Codec(Protocol):
    charset: frozenset[str]
    def encode(self, text: str) -> bytes: ...
    def newline(self, fill: int = 1) -> bytes: ...
    def decode(self, data: bytes) -> str: ...


class Link(Protocol):
    echoes_input: bool  # True when the link itself moves to a new line after input
    def write(self, data: bytes) -> None: ...
    def read(self, timeout: float) -> bytes: ...
    def discard_input(self) -> None: ...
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
        self._ser = serial.serial_for_url(port, baudrate=int(round(baud)), bytesize=bytesize,
                                          parity=serial.PARITY_NONE, stopbits=stopbits, timeout=0.25)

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

    def close(self) -> None:
        self._ser.close()


class Teletype:
    """Prints text and reads typed lines, keeping track of the carriage."""

    def __init__(self, link: Link, codec_factory: Callable[[], Codec], width: int = 72,
                 cr_fill: int = 1, echo_input: bool = False):
        self.link = link
        self.tx = codec_factory()
        self.rx = codec_factory()
        self.width = width
        self.cr_fill = cr_fill
        self.echo_input = echo_input
        self.column = 0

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
        if buf:
            self.link.write(bytes(buf))
        return len(buf)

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
        self.write("\a" * times)

    # Input -------------------------------------------------------------

    def read_line(self, prompt: str | None = None, timeout: float | None = None) -> str | None:
        """Wait for a line ending in CAR RET. Returns None on timeout.

        On a single current loop the keyboard prints its own characters, so
        nothing is echoed unless device.echo_input is set.
        """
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
