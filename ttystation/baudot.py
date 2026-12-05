"""Five-bit Baudot code: ITA2 and the US TTY variant.

Each code is the 5-bit value a UART sends when set to 5 data bits. The first
bit after the start bit is the least significant bit.
"""

from __future__ import annotations

NULL = 0x00
LF = 0x02
SPACE = 0x04
CR = 0x08
FIGS = 0x1B
LTRS = 0x1F

BELL = "\a"
WRU = "\x05"  # "who are you": asks the far end for its answer-back (ASCII ENQ)

# code -> (letters case, figures case). None means the code prints nothing.
_US_TABLE: dict[int, tuple[str, str | None]] = {
    0x01: ("E", "3"),
    0x02: ("\n", "\n"),
    0x03: ("A", "-"),
    0x04: (" ", " "),
    0x05: ("S", BELL),
    0x06: ("I", "8"),
    0x07: ("U", "7"),
    0x08: ("\r", "\r"),
    0x09: ("D", "$"),
    0x0A: ("R", "4"),
    0x0B: ("J", "'"),
    0x0C: ("N", ","),
    0x0D: ("F", "!"),
    0x0E: ("C", ":"),
    0x0F: ("K", "("),
    0x10: ("T", "5"),
    0x11: ("Z", '"'),
    0x12: ("L", ")"),
    0x13: ("W", "2"),
    0x14: ("H", "#"),
    0x15: ("Y", "6"),
    0x16: ("P", "0"),
    0x17: ("Q", "1"),
    0x18: ("O", "9"),
    0x19: ("B", "?"),
    0x1A: ("G", "&"),
    0x1C: ("M", "."),
    0x1D: ("X", "/"),
    0x1E: ("V", ";"),
}

# International ITA2 differs from US TTY in a few figures positions.
_ITA2_CHANGES: dict[int, str | None] = {
    0x05: "'",
    0x09: WRU,    # who are you: prints nothing, asks for the answer-back
    0x0B: BELL,
    0x0D: None,
    0x11: "+",
    0x14: None,
    0x1A: None,
    0x1E: "=",
}

_CONTROLS = {"\n", "\r", " ", BELL, WRU}


def table_for(variant: str) -> dict[int, tuple[str, str | None]]:
    if variant == "us":
        return dict(_US_TABLE)
    if variant == "ita2":
        table = dict(_US_TABLE)
        for code, fig in _ITA2_CHANGES.items():
            table[code] = (table[code][0], fig)
        return table
    raise ValueError(f"unknown Baudot variant {variant!r} (use 'us' or 'ita2')")


def printable_figures(variant: str = "us") -> str:
    """All printable figures-case characters, in code order."""
    table = table_for(variant)
    return "".join(
        fig for _, (_, fig) in sorted(table.items()) if fig and fig not in _CONTROLS
    )


def code_for(ch: str, variant: str = "us") -> tuple[int, int | None]:
    """The code for one character and the shift it needs (LTRS, FIGS, or None
    for space, CR and LF, which print the same in either shift)."""
    for code, (ltr, fig) in table_for(variant).items():
        if ch == ltr:
            return code, None if ch == fig else LTRS
        if ch == fig:
            return code, FIGS
    raise ValueError(f"character {ch!r} has no Baudot code")


def pulses(code: int, mark: str = "X", space: str = ".") -> str:
    """The five pulses of a code in the order they go down the wire, first
    pulse (least significant bit) on the left: D (0x09) is 'X..X.'."""
    return "".join(mark if code >> bit & 1 else space for bit in range(5))


class BaudotCodec:
    """Converts text to Baudot codes and back, tracking the shift state.

    Use one instance per direction: the machine's shift state while printing
    is independent of the shift state of its keyboard.
    """

    def __init__(self, variant: str = "us", unshift_on_space: bool = False):
        table = table_for(variant)
        self.variant = variant
        self.unshift_on_space = unshift_on_space
        self._table = table
        self._neutral = {"\n": LF, "\r": CR, " ": SPACE}
        self._letters: dict[str, int] = {}
        self._figures: dict[str, int] = {}
        for code, (ltr, fig) in table.items():
            if code in (LF, CR, SPACE):
                continue
            if ltr:
                self._letters[ltr] = code
            if fig:
                self._figures[fig] = code
        self.charset = frozenset(self._neutral) | frozenset(self._letters) | frozenset(self._figures)
        self._tx_shift: int | None = None  # unknown until the first shift is sent
        self._rx_shift = LTRS

    def reset(self) -> None:
        self._tx_shift = None
        self._rx_shift = LTRS

    # Sending -----------------------------------------------------------

    def encode(self, text: str) -> bytes:
        out = bytearray()
        for ch in text:
            if ch in self._neutral:
                out.append(self._neutral[ch])
                if ch == " " and self.unshift_on_space:
                    self._tx_shift = LTRS
            elif ch in self._letters:
                if self._tx_shift != LTRS:
                    out.append(LTRS)
                    self._tx_shift = LTRS
                out.append(self._letters[ch])
            elif ch in self._figures:
                if self._tx_shift != FIGS:
                    out.append(FIGS)
                    self._tx_shift = FIGS
                out.append(self._figures[ch])
            else:
                raise ValueError(f"character {ch!r} has no Baudot code; sanitize text first")
        return bytes(out)

    def newline(self, fill: int = 1) -> bytes:
        """CR, LF, then LTRS codes that give the carriage time to return."""
        out = bytes([CR, LF]) + bytes([LTRS]) * fill
        if fill:
            self._tx_shift = LTRS
        return out

    # Receiving ---------------------------------------------------------

    def decode(self, data: bytes) -> str:
        out = []
        for byte in data:
            code = byte & 0x1F
            if code == LTRS:
                self._rx_shift = LTRS
            elif code == FIGS:
                self._rx_shift = FIGS
            elif code == NULL:
                continue
            else:
                ltr, fig = self._table[code]
                ch = ltr if self._rx_shift == LTRS else fig
                if ch:
                    out.append(ch)
                if code == SPACE and self.unshift_on_space:
                    self._rx_shift = LTRS
        return "".join(out)


class AsciiCodec:
    """For converter boxes that accept plain ASCII and do the Baudot conversion
    themselves. The character set is still limited to what the machine prints."""

    def __init__(self, variant: str = "us", **_ignored):
        self.charset = BaudotCodec(variant).charset

    def reset(self) -> None:
        pass

    def encode(self, text: str) -> bytes:
        return text.encode("ascii", errors="ignore")

    def newline(self, fill: int = 1) -> bytes:
        return b"\r\n"

    def decode(self, data: bytes) -> str:
        return data.decode("ascii", errors="ignore").upper()
