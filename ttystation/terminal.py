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

from .baudot import WRU
from .text import sanitize, strip_controls, tear_line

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
    "bulletin": 5,      # a big story on the wire, in idle mode (as the news wires rang)
    "long_seconds": 60, # printing this long, then waiting for the visitor, rings once
}
BELL_GAP = 0.4          # seconds between rings, so each one is heard


# The keys keep their original jobs. BREAK interrupts, as it interrupted a
# sending station: it stops a printout, or abandons a question, and the
# station goes back to its menu. CAR RET returns the carriage and ends a typed
# line. LINE FEED only feeds paper. WRU (FIGS+D on ITA2 machines) asks "who
# are you?", and the station answers with its answer-back.
BREAK_STOP = "BREAK key on the Teletype"
# Only when BREAK cannot be detected on this setup: CAR RET stops the news
# instead (see stop_on_return).
RETURN_STOP = "CAR RET pressed on the Teletype"
BREAK_SETTLE = 0.5  # after BREAK, let the open line close before listening again
ANSWERBACK_LENGTH = 20  # an answer-back drum had about 20 positions
ECHO_SETTLE = 2.0  # seconds after stop_on_return starts in which a late echo is expected
ECHO_LOOKAHEAD = 4  # a code this near the front of the expected echo is echo
ECHO_PROOF = 3      # matched codes before a CAR RET can be taken for echo
CR_CODE = 0x08      # CAR RET in Baudot
BLANK_CODE = 0x00   # what CAR RET often becomes when pressed mid-character (see _return_pressed)


MAX_INPUT = 500  # characters kept from one typed line (about 7 lines of paper)


MENU_WORD = "MENU"


class MainMenu(Exception):
    """MENU was typed at a question: go straight back to the main menu, from
    however deep in menus the visitor or operator is (see Station)."""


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
    you see is what it would print, at roughly the same speed. The screen
    behaves like paper: after a CAR RET without LINE FEED, a space leaves what
    is printed as it is, and a different character struck on top of another
    shows as a solid block, as the inked overstrike would look.
    """

    echoes_input = True
    OVERSTRUCK = "\u2588"  # a full block: two or more characters struck in one place

    def __init__(self, codec_factory: Callable[[], Codec], speed: float = 1.0,
                 stream=None, input_fn: Callable[[], str] = input,
                 secret_fn: Callable[[], str] | None = None):
        self._display = codec_factory()
        self._keyboard = codec_factory()
        self._delay = CHAR_TIME / speed if speed > 0 else 0.0
        self._stream = stream or sys.stdout
        self._input = input_fn
        self._secret = secret_fn  # reads a line without showing it (tests)
        self._hidden = False
        self._saved_tty = None    # the terminal's settings while its echo is off
        self._paper: list[str] = []  # what is printed on the current line
        self._column = 0

    @property
    def hide_input(self) -> bool:
        """True while a password is typed: the terminal does not show the keys.
        Echo is switched off before anything is typed, since a terminal shows
        keys as they arrive, not when they are read."""
        return self._hidden

    @hide_input.setter
    def hide_input(self, on: bool) -> None:
        self._hidden = on
        if self._input is not input or sys.platform == "win32":
            return  # Windows: getpass reads the line unseen (see _read_typed)
        try:
            import termios
            if not sys.stdin.isatty():
                return
            fd = sys.stdin.fileno()
            if on and self._saved_tty is None:
                self._saved_tty = termios.tcgetattr(fd)
                quiet = termios.tcgetattr(fd)
                quiet[3] &= ~termios.ECHO
                termios.tcsetattr(fd, termios.TCSADRAIN, quiet)
            elif not on and self._saved_tty is not None:
                termios.tcsetattr(fd, termios.TCSADRAIN, self._saved_tty)
                self._saved_tty = None
        except (ImportError, OSError, ValueError):
            pass

    def _show(self, text: str) -> None:
        try:
            self._stream.write(text)
        except UnicodeEncodeError:  # a console that cannot show the block
            self._stream.write(text.replace(self.OVERSTRUCK, "#"))
        self._stream.flush()

    def _strike(self, ch: str) -> str:
        """What the paper shows after ch is printed at the current column."""
        if ch == "\r":
            self._column = 0
            return ch
        if ch == "\n":
            self._paper, self._column = [], 0
            return ch
        if ch == "\a":
            return ch
        while len(self._paper) <= self._column:
            self._paper.append(" ")
        there = self._paper[self._column]
        if ch != " " and there not in (" ", ch):
            ch = self.OVERSTRUCK
        elif ch == " ":
            ch = there  # a space does not erase ink
        self._paper[self._column] = ch
        self._column += 1
        return ch

    def _new_line(self) -> None:
        """The person pressed RETURN: the screen is on a fresh line."""
        self._paper, self._column = [], 0

    def write(self, data: bytes) -> None:
        for byte in data:
            text = self._display.decode(bytes([byte]))
            if text:
                self._show("".join(self._strike(ch) for ch in text))
            if self._delay:
                time.sleep(self._delay)

    def read(self, timeout: float) -> bytes:
        """A whole typed line (RETURN ends it). On macOS and Linux, b"" if
        nothing was typed within timeout, so waiting questions can time out
        and idle mode can print; elsewhere it waits for the line."""
        if self._input is input and sys.platform != "win32":
            import select
            try:
                if not select.select([sys.stdin], [], [], timeout)[0]:
                    return b""
            except (OSError, ValueError):
                pass
        line = sanitize(self._read_typed(), self._keyboard.charset)
        self._new_line()
        return self._keyboard.encode(line) + self._keyboard.encode("\r")

    def _read_typed(self) -> str:
        if not self.hide_input:
            return self._input()
        if self._secret is not None:
            return self._secret()
        if self._saved_tty is not None:  # echo is off: RETURN does not move the cursor
            line = self._input()
            self._show("\n")
            return line
        if self._input is input and sys.platform == "win32" and sys.stdin.isatty():
            import getpass
            return getpass.getpass("")
        return self._input()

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
            self._new_line()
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
                 bell: dict | None = None, answerback: str = "", tear_lines: bool = True,
                 tear_feed: int = 6):
        self.link = link
        self.tear_lines = tear_lines  # [printer] tear_lines: TEAR HERE between printouts
        self.tear_feed = tear_feed    # lines to bring a tear line up to the tear bar
        self.tx = codec_factory()
        self.rx = codec_factory()
        self.width = width
        self.cr_fill = cr_fill
        self.echo_input = echo_input
        self.stop_on_break = stop_on_break
        self.answerback = sanitize(answerback, self.tx.charset)[:ANSWERBACK_LENGTH].strip()
        self.column = 0
        self.stop = StopSwitch()
        self.bell_settings = {**BELL_DEFAULTS, **(bell or {})}
        self._stop_on_return = False
        self._echo: deque[int] = deque(maxlen=3 * STOP_CHUNK)  # sent codes that may come back
        self._echo_heard = 0  # codes of our own output heard back: is there a loop echo?
        self._echo_seen: deque[int] = deque(maxlen=ECHO_LOOKAHEAD)  # echo just matched
        self._maybe_typed = False  # a CAR RET that was typed, or the first echo heard
        self._resync_until = 0.0
        self.quiet_codes = 0  # codes printed since the last bell or keyboard input
        self.menu_word = False  # the station sets this: MENU at any question raises MainMenu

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
            self._echo.extend(chunk)  # always: an echo can arrive after stop_on_return begins

    def check_stop(self) -> None:
        """Raise PrintStopped if a stop was requested. Programs that wait for
        something other than the keyboard call this while they wait."""
        # While listening for CAR RET, _return_pressed reads the input itself
        # (BREAK arrives as code 0 and stops there too); reading it here as
        # well would swallow the echo it keeps track of.
        if (self.stop_on_break and not self._stop_on_return and not self.stop.requested
                and self.link.break_received()):
            self._break_settle()
            self.stop.request(BREAK_STOP)
        if self._stop_on_return and not self.stop.requested and self._return_pressed():
            self.stop.request(RETURN_STOP)
        if self.stop.requested:
            raise PrintStopped(self.stop.reason)

    @contextmanager
    def stop_on_return(self):
        """While inside, CAR RET typed on the Teletype stops the printout
        (PrintStopped with reason RETURN_STOP). Other keys are ignored. For
        long broadcasts a visitor may want to cut short."""
        self.link.discard_input()
        # The echo of what was printed just before may still be on its way;
        # for a moment, skip anything that matches recent output.
        self._resync_until = time.monotonic() + ECHO_SETTLE
        self._echo_seen.clear()
        self._maybe_typed = False
        self._stop_on_return = True
        try:
            yield
        finally:
            self._stop_on_return = False

    def _return_pressed(self) -> bool:
        """True if CAR RET was typed. On a single current loop the computer
        hears what it sends, in order; those codes are skipped. Anything else
        was typed. Only CAR RET counts, plus BLANK: a key pressed while the
        machine prints garbles that character, and CAR RET's single mark
        pulse, overlapping a space, leaves an all-space BLANK. (BREAK reads as
        BLANK too, and stopping for it is right.) A CAR RET is only taken for
        echo once our output has been heard coming back; without a loop echo
        (the simulator, a separate keyboard) every CAR RET was typed."""
        read = getattr(self.link, "read_waiting", None)
        data = read() if read else b""
        if self._maybe_typed and not data:
            return True  # no echo followed it: it was typed
        settling = time.monotonic() < self._resync_until
        proven = self._echo_heard >= ECHO_PROOF
        for byte in data:
            code = byte & 0x1F
            stops = code in (CR_CODE, BLANK_CODE)
            ahead = [c & 0x1F for c in self._echo]
            look = ahead if settling else ahead[:ECHO_LOOKAHEAD]
            if code in look:
                # Echo; anything before it was lost or garbled by a keypress.
                for _ in range(look.index(code) + 1):
                    self._echo_seen.append(self._echo.popleft() & 0x1F)
                if not stops:
                    self._echo_heard += 1
                    self._maybe_typed = False  # the echo goes on: what came before was echo too
                elif not proven:
                    self._maybe_typed = True   # judged at the next look
                continue
            if stops and proven and code in self._echo_seen:
                continue  # echo, after a garbled character threw the matching ahead
            if stops:
                return True
        return False

    def _break_settle(self) -> None:
        """BREAK holds the line open for as long as it is pressed: wait, then
        drop what arrived, so it is not read as typing afterwards."""
        time.sleep(BREAK_SETTLE)
        self.link.discard_input()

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
        """Word-wrap text to the platen width. A paragraph is words only: any
        BELL or line-ending code in it (from a feed, say) is not passed on."""
        self.start_line()
        clean = sanitize(strip_controls(text), self.charset)
        sub = indent if subsequent_indent is None else subsequent_indent
        for row in textwrap.wrap(clean, self.width, initial_indent=indent, subsequent_indent=sub) or [""]:
            self.line(row)

    def tear_top(self) -> None:
        """A tear line where a keepsake printout starts, if the station
        prints them."""
        if self.tear_lines:
            self.start_line()
            self.line(tear_line(self.width))
            self.newline()

    def tear(self, feed: int | None = None) -> None:
        """The end of a printout: a tear line, then the paper fed up so the
        line reaches the tear bar. feed: lines to feed (a program's own
        feed_lines); None: [printer] tear_feed, and none without tear lines."""
        self.start_line()
        if self.tear_lines:
            self.newline()
            self.line(tear_line(self.width))
        if feed is None:
            feed = self.tear_feed if self.tear_lines else 0
        if feed:
            self.newline(feed)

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

    def read_line(self, prompt: str | None = None, timeout: float | None = None,
                  quiet_timeout: bool = False) -> str | None:
        """Wait for a line ending in CAR RET. Returns None on timeout.

        On a single current loop the keyboard prints its own characters, so
        nothing is echoed unless device.echo_input is set. LINE FEED only feeds
        the paper. BREAK abandons the question (PrintStopped, reason
        BREAK_STOP) when stop_on_break is set. WRU gets the answer-back, and
        the question is asked again.

        quiet_timeout: a look-up while waiting (idle mode). The timeout counts
        only while nothing is typed, and leaves the carriage where it is.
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
                if remaining <= 0 and quiet_timeout and chars:
                    deadline, remaining = None, 0.25  # someone is typing: wait for them
                elif remaining <= 0 and quiet_timeout:
                    return None
                elif remaining <= 0:
                    self._end_input()
                    return None
                wait = min(wait, remaining)
            data = self.link.read(wait)
            if not data:
                continue
            if self.stop_on_break and 0 in data:  # BREAK: the line opened (see SerialLink)
                self.quiet_codes = 0
                self._break_settle()
                raise PrintStopped(BREAK_STOP)
            for ch in self.rx.decode(data):
                if ch == "\r":
                    self.quiet_codes = 0
                    self._end_input()
                    answer = "".join(chars).strip()
                    if self.menu_word and answer.replace(" ", "") == MENU_WORD:
                        raise MainMenu
                    return answer
                if ch == WRU:
                    self.quiet_codes = 0
                    self.answer_back()
                    if prompt:
                        self.write(prompt)
                    chars.clear()  # the visitor starts the answer again
                    break
                if ch in "\n\a\x00":
                    continue  # LINE FEED fed the paper; BELL rang; BLANK prints nothing
                if len(chars) >= MAX_INPUT:
                    continue  # a line this long is a stuck key, or mischief
                chars.append(ch)
                if self.echo_input:
                    self.write(ch)
                elif not self.link.echoes_input:
                    self.column += 1

    def read_secret(self, prompt: str, timeout: float | None = None, width: int = 12) -> str | None:
        """read_line for a password. The keyboard prints what is typed, so,
        as timesharing systems did on Teletypes, a patch of overstruck letters
        is printed first and the password is typed on top of it, unreadable.
        Where the station echoes the keys itself, it simply does not. The
        simulator draws the patch as a black bar and hides the typing."""
        self.write(prompt)
        start = self.column
        if not self.echo_input and start + width <= self.width:  # the keys will print
            for blot in ("M" * width, "W" * width, "X" * width):
                self.write(blot + "\r" + " " * start)
        saved, self.echo_input = self.echo_input, False
        hides = hasattr(self.link, "hide_input")  # the simulator: do not show the keys
        if hides:
            self.link.hide_input = True
        try:
            return self.read_line(None, timeout=timeout)
        finally:
            self.echo_input = saved
            if hides:
                self.link.hide_input = False

    def answer_back(self) -> None:
        """Reply to WRU the way an answer-back drum did: with the station's
        identity, on a line of its own."""
        self.start_line()
        self.line(self.answerback or "NO ANSWER-BACK")
        # On a single loop our own answer comes back as input: let it pass.
        time.sleep(BREAK_SETTLE)
        self.link.discard_input()

    def _end_input(self) -> None:
        if self.link.echoes_input:
            self.column = 0
        else:
            self.newline()  # the visitor's CAR RET returned the carriage; add the line feed

    def close(self) -> None:
        self.link.close()
