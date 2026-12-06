"""The printed telegram: a period-style blank typed by the machine itself.

There is no printed telegram paper at the station, so the Teletype types the
blank as well: a box across the full width of the paper holds what the blank
would have had printed on it (class of service, the title, the symbols), and
the message is then typed plain below it against the left margin, as the
receiving machine typed it on a real blank:

    1205P PST DEC 06 26 TS001
    TS001 CK 9 PD TELETYPE STATION 910 3561
    NL MARGARET SMITH
    HAPPY BIRTHDAY STOP SEE YOU SATURDAY STOP LOVE DIMA

    (9).

Only characters every Teletype prints are used for the box (. - : ' and
letters), in the US and the international code alike. Every boxed line is a
full line of the platen, about 12 seconds at 60 words a minute, which is why
only the blank's heading is boxed. Kept apart from the program so the web page
can show the same layout.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

STYLES = ("classic", "plain")
CLASSES = {"": "FULL RATE", "DL": "DAY LETTER", "NL": "NIGHT LETTER", "LT": "LETTER TELEGRAM"}

SIDE = 18                      # width of each small box in the heading, borders included
MIN_CLASSIC_WIDTH = 4 + 2 * SIDE + 16   # the title needs 15 columns between the small boxes

LEFT_BOX = ["CLASS OF SERVICE", "THIS IS A FAST", "MESSAGE UNLESS", "ITS CLASS IS", "SHOWN ABOVE."]
RIGHT_BOX = ["    SYMBOLS", "DL  DAY LETTER", "NL  NIGHT LETTER", "LT  LETTER", "    TELEGRAM"]
FILING_NOTE = "THE FILING TIME SHOWN IN THE DATE LINE IS LOCAL TIME AT POINT OF ORIGIN."
TITLE = "T E L E G R A M"


def telegram_body(message: str) -> str:
    """Periods become STOP, as in a real telegram."""
    body = re.sub(r"\.(\s+|$)", " STOP ", message.strip())
    return re.sub(r" {2,}", " ", body).strip()


def word_count(text: str) -> int:
    return len(text.split())


@dataclass
class Telegram:
    to: str
    body: str                  # the message, STOPs already in
    sender: str = ""
    service: str = ""          # "", "DL", "NL" or "LT"
    number: str = ""           # the station's message number, e.g. "TS001"
    filed: datetime | None = None

    @property
    def text(self) -> str:
        """What is typed as the message: the body, then the signature, as on
        a real telegram."""
        return f"{self.body} {self.sender}".strip()

    @property
    def words(self) -> int:
        return word_count(self.text)


def _fit(text: str, width: int) -> str:
    return text[:width]


def _clean(text: str, charset) -> str:
    """Only what the machine prints, so the columns of the box stay true
    (a character the machine cannot print would otherwise drop out and pull
    the right-hand border in)."""
    from .text import sanitize
    text = sanitize(text, charset) if charset is not None else text.upper()
    return " ".join(text.split())


def heading(width: int, name: str, place: str, charset=None) -> list[str]:
    """The boxed heading, exactly `width` columns wide. Empty if the paper
    is too narrow for it."""
    if width < MIN_CLASSIC_WIDTH:
        return []
    inner = width - 4
    middle = inner - 2 * SIDE
    side_top = "." + "-" * (SIDE - 2) + "."
    side_bottom = "'" + "-" * (SIDE - 2) + "'"
    left = [side_top] + [":" + _fit(t, SIDE - 2).ljust(SIDE - 2) + ":" for t in LEFT_BOX] + [side_bottom]
    right = [side_top] + [":" + _fit(t, SIDE - 2).ljust(SIDE - 2) + ":" for t in RIGHT_BOX] + [side_bottom]
    mid = ["", TITLE, "", _clean(name, charset), "", _clean(place, charset), ""]
    rows = [l + _fit(m, middle).center(middle) + r for l, m, r in zip(left, mid, right)]
    lines = ["." + "-" * (width - 2) + "."]
    lines += [": " + row + " :" for row in rows]
    lines.append("'" + "-" * (width - 2) + "'")
    return lines


def _zone(dt: datetime) -> str:
    """'PST', or nothing where the system has only a long name for it."""
    zone = dt.strftime("%Z") if dt.tzinfo else time.strftime("%Z", time.localtime(dt.timestamp()))
    return zone if zone.isalpha() and len(zone) <= 4 else ""


def date_line(dt: datetime, number: str) -> str:
    """'1205P PST DEC 06 26 TS001', as on the date line of a real telegram."""
    hour = dt.hour % 12 or 12
    when = f"{hour}{dt:%M}{'A' if dt.hour < 12 else 'P'}"
    parts = [when, _zone(dt), f"{dt:%b %d %y}".upper(), number]
    return " ".join(p for p in parts if p)


def render(telegram: Telegram, style: str, width: int, name: str, place: str = "",
           telex_number: str = "", charset=None, origin: str = "") -> list[str]:
    """The telegram as lines to type, top to bottom. name and place: the
    station it is typed at. origin: where it was filed, if not at this
    station (WEB for one sent from the web page)."""
    import textwrap
    filed = telegram.filed or datetime.now()
    to = _clean(telegram.to, charset) or "WHOM IT MAY CONCERN"
    text = _clean(telegram.text, charset)
    name = _clean(name, charset)
    body = textwrap.wrap(text, width) or [""]

    if style == "plain" or width < MIN_CLASSIC_WIDTH:
        sender = _clean(telegram.sender, charset) or "A FRIEND"
        message = textwrap.wrap(_clean(telegram.body, charset), width) or [""]
        from .text import stamp
        return (["-" * width, f"{name} TELEGRAM", f"CK {word_count(telegram.body)}  {stamp(filed)}", "",
                 f"TO  {to}", ""] + message + ["", f"FROM  {sender}", "-" * width])

    lines = heading(width, name, place, charset)
    lines += textwrap.wrap(FILING_NOTE, width)
    lines.append("")
    lines.append(_fit(date_line(filed, telegram.number), width))
    route = [telegram.number, f"CK {telegram.words}", "PD"]
    route += [_clean(origin, charset)] if origin else [name, telex_number]
    lines.append(_fit(" ".join(p for p in route if p), width))
    lines.append(_fit(" ".join(p for p in (telegram.service, to) if p), width))
    lines += body
    lines += ["", f"({telegram.words})."]
    return lines


SHEETS = ("auto", "half", "full", "off")
TEAR = "TEAR HERE"


def tear_line(width: int) -> str:
    """'- - - - - TEAR HERE - - - - -', across the paper."""
    dashes = "- " * width
    if width < len(TEAR) + 6:
        return dashes[:width].rstrip()
    left = dashes[:(width - len(TEAR) - 2) // 2].rstrip()
    line = f"{left} {TEAR} "
    return line + dashes[:width - len(line)].rstrip()


def sheet_size(lines: int, sheet: str, full: int) -> int:
    """Lines from tear line to tear line: half a sheet when the telegram fits
    on one, else a full sheet ("auto"); or always half or full, growing by half
    sheets for a telegram that will not fit. 0: no tear lines."""
    if sheet not in ("auto", "half", "full") or full < 4:
        return 0
    half = full // 2
    size = full if sheet == "full" else half
    while size < lines + 1:   # the telegram's lines, then the bottom tear line
        size += half
    return size


def initials(name: str) -> str:
    """'TELETYPE STATION' -> 'TS': the office letters in message numbers."""
    letters = "".join(w[0] for w in re.findall(r"[A-Z]+", name.upper()))[:3]
    return letters or "TT"


class Numbers:
    """The station's telegram numbers, 001 to 999 and round again, kept in a
    small file so they go on counting after a restart."""

    def __init__(self, path: Path):
        self.path = path

    def next(self, name: str) -> str:
        try:
            last = int(self.path.read_text().strip())
        except (OSError, ValueError):
            last = 0
        number = last % 999 + 1
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(str(number))
        except OSError:
            pass  # a number that repeats after a restart is no great harm
        return f"{initials(name)}{number:03d}"
