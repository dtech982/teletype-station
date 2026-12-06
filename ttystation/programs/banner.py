"""Name banner: the visitor's name in large block letters to tear off and keep.

Letters are 7 lines tall and drawn with their own character, so a D is made of
D's and the whole banner prints in the letters shift without any shift codes.
The banner prints across the page, not sideways along it, so a name takes
about a minute rather than ten. Two sizes: double width when the name fits,
otherwise single width, wrapping onto more rows if needed.
"""

from __future__ import annotations

from ..terminal import CHAR_TIME, Teletype
from ..text import sanitize, stamp
from .base import Program

HEIGHT = 7

# 5x7 glyphs, '#' marks ink. Punctuation is narrower.
FONT: dict[str, list[str]] = {
    "A": [".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "B": ["####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."],
    "C": [".###.", "#...#", "#....", "#....", "#....", "#...#", ".###."],
    "D": ["####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."],
    "E": ["#####", "#....", "#....", "####.", "#....", "#....", "#####"],
    "F": ["#####", "#....", "#....", "####.", "#....", "#....", "#...."],
    "G": [".###.", "#...#", "#....", "#.###", "#...#", "#...#", ".####"],
    "H": ["#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "I": [".###.", "..#..", "..#..", "..#..", "..#..", "..#..", ".###."],
    "J": ["..###", "...#.", "...#.", "...#.", "...#.", "#..#.", ".##.."],
    "K": ["#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"],
    "L": ["#....", "#....", "#....", "#....", "#....", "#....", "#####"],
    "M": ["#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"],
    "N": ["#...#", "#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#"],
    "O": [".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "P": ["####.", "#...#", "#...#", "####.", "#....", "#....", "#...."],
    "Q": [".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"],
    "R": ["####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"],
    "S": [".####", "#....", "#....", ".###.", "....#", "....#", "####."],
    "T": ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."],
    "U": ["#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "V": ["#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."],
    "W": ["#...#", "#...#", "#...#", "#.#.#", "#.#.#", "#.#.#", ".#.#."],
    "X": ["#...#", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "#...#"],
    "Y": ["#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."],
    "Z": ["#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"],
    "'": ["##", "##", ".#", "#.", "..", "..", ".."],
    "-": ["....", "....", "....", "####", "....", "....", "...."],
    ".": ["..", "..", "..", "..", "..", "##", "##"],
}
WORD_GAP = 3  # blank columns between words, before scaling
NAME_CHARS = set(FONT) | {" "}


def clean_name(text: str, charset: frozenset[str], max_chars: int) -> str:
    """Uppercase, keep only what the font can draw, collapse spaces, shorten."""
    kept = "".join(c for c in sanitize(text, charset) if c in NAME_CHARS)
    return " ".join(kept.split())[:max_chars].strip()


def text_width(text: str, scale: int) -> int:
    """Printed width of a row, matching render_row: one blank column between
    letters, WORD_GAP between words."""
    width = 0
    for i, ch in enumerate(text):
        if ch == " ":
            width += WORD_GAP
        else:
            width += len(FONT[ch][0]) + (1 if i and text[i - 1] != " " else 0)
    return width * scale


def _rows(name: str, scale: int, width: int) -> list[str] | None:
    """Split the name into rows of words that fit. None if a word is too wide."""
    rows: list[str] = []
    for word in name.split():
        if text_width(word, scale) > width:
            return None
        if rows and text_width(rows[-1] + " " + word, scale) <= width:
            rows[-1] += " " + word
        else:
            rows.append(word)
    return rows


def _split_long_words(name: str, width: int) -> list[str]:
    """Single width, breaking any word too long for one row."""
    pieces: list[str] = []
    for word in name.split():
        while text_width(word, 1) > width:
            cut = len(word)
            while text_width(word[:cut], 1) > width:
                cut -= 1
            pieces.append(word[:cut])
            word = word[cut:]
        pieces.append(word)
    return _rows(" ".join(pieces), 1, width) or []


def render_row(text: str, scale: int) -> list[str]:
    lines = []
    for y in range(HEIGHT):
        cells: list[str] = []
        for i, ch in enumerate(text):
            if ch == " ":
                cells.append(" " * WORD_GAP * scale)
                continue
            if i and text[i - 1] != " ":
                cells.append(" " * scale)
            cells.append("".join((ch if px == "#" else " ") * scale for px in FONT[ch][y]))
        lines.append("".join(cells))
    return lines


def render_banner(name: str, width: int, max_double_rows: int = 2) -> list[str]:
    """All the banner's lines, centred, with trailing spaces removed (spaces at
    the end of a line still cost time to send)."""
    rows = _rows(name, 2, width)
    scale = 2
    if rows is None or len(rows) > max_double_rows:
        rows, scale = _split_long_words(name, width), 1
    out: list[str] = []
    for r, row in enumerate(rows):
        if r:
            out.append("")
        pad = (width - text_width(row, scale)) // 2
        out.extend((" " * pad + line).rstrip() for line in render_row(row, scale))
    return out


def read_name(tty: Teletype, settings: dict) -> str | None:
    """Ask for a name. Returns None if the visitor typed nothing or walked away."""
    answer = tty.read_line("YOUR NAME: ", timeout=settings["idle_timeout"])
    if answer is None:
        tty.line("NO ANSWER. RETURNING TO MENU.")
        return None
    name = clean_name(answer, tty.charset, settings["max_chars"])
    if not name:
        tty.line("NO NAME GIVEN. RETURNING TO MENU.")
        return None
    return name


class BannerProgram(Program):
    key = "B"
    title = "YOUR NAME IN BIG LETTERS"

    def run(self, tty: Teletype) -> None:
        tty.line(f"TYPE YOUR NAME, UP TO {self.settings['max_chars']} LETTERS, THEN CAR RET.")
        name = read_name(tty, self.settings)
        if name is None:
            return
        lines = render_banner(name, tty.width)
        seconds = round(sum(len(line) + 2 for line in lines) * CHAR_TIME)
        tty.line(f"PRINTING. ABOUT {seconds} SECONDS. TEAR IT OFF WHEN THE PAPER STOPS.")
        tty.newline()
        tty.tear_top()
        tty.newline()
        for line in lines:
            tty.line(line)
        tty.newline()
        caption = f"{self.config['station']['name']}  {stamp()}"
        tty.line(caption.center(tty.width).rstrip())
        tty.tear(self.settings["feed_lines"])  # move the banner up past the tear bar
        tty.ring("done")
