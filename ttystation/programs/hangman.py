"""Hangman: the visitor guesses a word one letter at a time.

Each turn prints on one line, so a game uses little paper:

    - E - E - R - - -   MISSES: QZ (4 LEFT)   LETTER: A

Where the station is online ([hangman] online), each game's word comes
from Datamuse (api.datamuse.com, free and keyless), on a theme the visitor
is not told: ? buys it as a hint for one miss, and a lost game ends with it:

    A WORD ABOUT SHIPS. THAT COSTS A MISS.

([hangman] show_theme announces it at the start instead, for an easier
game.) The last RECENT words are not picked again, online or not.

Only common nouns of 5 to 10 letters are kept, and they go through the
station's word filter. Every list that arrives is saved in the cache
folder, so with the internet down a game still gets a theme from an earlier
list; with none saved, it uses the built-in words. After a failed download
the station stays off the internet for a while (RETRY_MINUTES), so visitors
are not kept waiting on a dead connection. A station's own [hangman] words
are always used as they are.
"""

from __future__ import annotations

import json
import logging
import random
import time
import urllib.parse
from collections import deque
from pathlib import Path

from ..terminal import Teletype
from .base import Program
from .games import IDLE_MESSAGE, play_again, plural

log = logging.getLogger(__name__)

WORDS = """
TELEGRAPH TELETYPE MESSAGE CARRIAGE PLATEN RIBBON PRINTER SIGNAL STATION
OPERATOR KEYBOARD MACHINE PAPER BULLETIN TELEGRAM WIRELESS RADIO ANTENNA
CIRCUIT BATTERY ENGINE ROCKET AIRSHIP LOCOMOTIVE STEAMSHIP RAILWAY
LIGHTHOUSE HARBOR COMPASS LANTERN WINDMILL BICYCLE TRUMPET VIOLIN PIANO
MUSEUM LIBRARY NEWSPAPER JOURNAL CAMERA PICTURE THEATER ORCHESTRA
MOUNTAIN VOLCANO GLACIER ISLAND DESERT FOREST CANYON THUNDER RAINBOW
BLIZZARD HURRICANE WEATHER SUNSHINE OCEAN RIVER MEADOW ORCHARD GARDEN
GIRAFFE ELEPHANT PENGUIN DOLPHIN OCTOPUS KANGAROO BUTTERFLY SQUIRREL
PUMPKIN BISCUIT PANCAKE SANDWICH LEMONADE CHOCOLATE POPCORN PRETZEL
JIGSAW PUZZLE MYSTERY TREASURE DETECTIVE PIRATE CASTLE KNIGHT WIZARD
""".split()

# Themes for words from the internet, written to follow "A WORD ABOUT".
# (Each was tried against Datamuse: some subjects, like PIRATES or THE CIRCUS,
# bring back too few good words.)
THEMES = (
    "THE OCEAN", "HARBORS", "SHIPS", "RAILROADS", "AIRPLANES", "RADIO", "NEWSPAPERS", "MUSIC",
    "THE THEATER", "PAINTING", "MUSEUMS", "MAGIC", "CASTLES", "KNIGHTS", "MOUNTAINS",
    "THE FOREST", "THE FARM", "GARDENS", "BIRDS", "THE WEATHER", "CLOTHING",
    "SCHOOL", "HOLIDAYS", "INVENTIONS",
)
WORDS_URL = "https://api.datamuse.com/words?ml={query}&topics={query}&md=fp&max=100"
CACHE_NAME = "hangman-words.json"
RETRY_MINUTES = 10   # after a failed download, how long to use saved words without trying
MIN_WORDS = 8        # fewer usable words than this and a theme is not used
MAX_WORDS = 15       # the best matches only: further down, the words stray from the theme
# Words a theme can bring that are no fun to guess at a public machine.
AVOID = {"SLAVE", "SLAVERY", "CORPSE", "MURDER", "SUICIDE", "TOILET", "POLICE", "PRISON",
         "WEAPON", "BULLET", "VICTIM", "DISEASE", "CANCER", "FUNERAL", "COFFIN", "TORTURE"}

RECENT = 50          # words not to pick again soon
_offline_until = 0.0  # time.monotonic() before which no download is tried
_recent: deque[str] = deque(maxlen=RECENT)


def fresh(choices: list[tuple[str, str]]) -> tuple[str, str]:
    """A (word, theme) not used lately, if there is one, and remember it."""
    unused = [c for c in choices if c[0] not in _recent] or choices
    choice = random.choice(unused)
    _recent.append(choice[0])
    return choice


def theme_query(theme: str) -> str:
    """'THE POST OFFICE' -> 'post office', 'BIRDS' -> 'bird': Datamuse does
    better with one thing than with many."""
    words = theme.lower().split()
    if words[:1] == ["the"]:
        words = words[1:]
    if words and words[-1].endswith("s") and not words[-1].endswith("ss"):
        words[-1] = words[-1][:-1]
    return " ".join(words)


def words_from_reply(data: bytes, theme: str) -> list[str]:
    """The good hangman words in a Datamuse reply, best matches first."""
    try:
        items = json.loads(data)
    except ValueError:
        return []
    skip = set(theme_query(theme).upper().split())
    out: list[str] = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        word = str(item.get("word", "")).upper()
        tags = item.get("tags") or []
        freq = next((t[2:] for t in tags if isinstance(t, str) and t.startswith("f:")), None)
        try:
            common = freq is not None and 1 <= float(freq) <= 200
        except ValueError:
            common = False
        if (word.isascii() and word.isalpha() and 5 <= len(word) <= 10 and "n" in tags
                and "prop" not in tags and common and word not in skip and word not in AVOID
                and not word.endswith("ING")
                and not (word.endswith("S") and not word.endswith("SS"))
                and word not in out):
            out.append(word)
    return out[:MAX_WORDS]


class Hangman:
    """The game itself, without any printing."""

    def __init__(self, word: str, max_misses: int = 6):
        self.word = word.upper()
        self.max_misses = max_misses
        self.found: set[str] = set()
        self.misses: list[str] = []
        self.solved = False

    @property
    def misses_left(self) -> int:
        return self.max_misses - len(self.misses)

    @property
    def over(self) -> bool:
        return self.solved or self.misses_left <= 0

    def pattern(self) -> str:
        return " ".join(c if c in self.found else "-" for c in self.word)

    def guess(self, text: str) -> str:
        """Returns one of: hit, miss, repeat, invalid, solved, wrong_word."""
        text = "".join(c for c in text.upper() if c.isalpha())
        if not text:
            return "invalid"
        if len(text) > 1:
            if text == self.word:
                self.found.update(self.word)
                self.solved = True
                return "solved"
            self.misses.append("*")  # a wrong whole word costs a miss
            return "wrong_word"
        if text in self.found or text in self.misses:
            return "repeat"
        if text in self.word:
            self.found.add(text)
            if set(self.word) <= self.found:
                self.solved = True
            return "hit"
        self.misses.append(text)
        return "miss"


class HangmanProgram(Program):
    key = "H"
    title = "HANGMAN"

    def words(self) -> list[str]:
        custom = [w.upper() for w in self.settings.get("words", []) if w.isalpha()]
        return custom or WORDS

    def cache_path(self) -> Path:
        return Path(self.config["station"].get("cache_dir", "cache")) / CACHE_NAME

    def saved_themes(self) -> dict[str, list[str]]:
        try:
            saved = json.loads(self.cache_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(saved, dict):
            return {}
        return {str(k): [str(w) for w in v if isinstance(w, str)]
                for k, v in saved.items() if isinstance(v, list)}

    def save_theme(self, theme: str, words: list[str]) -> None:
        saved = self.saved_themes()
        saved[theme] = words
        path = self.cache_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(saved, indent=1), encoding="utf-8")
        except OSError as exc:
            log.warning("could not save hangman words: %s", exc)

    def themes(self) -> list[str]:
        own = [str(t).upper() for t in self.settings.get("themes") or [] if str(t).strip()]
        return own or list(THEMES)

    def fetch_theme(self, theme: str, tty: Teletype) -> list[str]:
        """Words for a theme from the internet, or [] (and a rest from trying)."""
        global _offline_until
        from ..net import FetchError, fetch
        url = WORDS_URL.format(query=urllib.parse.quote(theme_query(theme)))
        agent = self.config.get("news", {}).get("user_agent", "ttystation")
        try:
            data = fetch(url, float(self.settings.get("online_timeout", 3)), agent,
                         check=tty.check_stop)
        except FetchError as exc:
            log.info("hangman words: %s; using saved words for %d minutes", exc, RETRY_MINUTES)
            _offline_until = time.monotonic() + RETRY_MINUTES * 60
            return []
        return words_from_reply(data, theme)

    def pick(self, tty: Teletype) -> tuple[str, str]:
        """A word, and its theme ("" for none): from the internet if the
        station is online, else a saved theme, else the built-in list."""
        if self.settings.get("words") or not self.settings.get("online", True):
            return fresh([(w, "") for w in self.words()])
        from ..wordfilter import from_settings
        word_filter = from_settings(self.config.get("telegram"))

        def usable(words: list[str]) -> list[str]:
            return [w for w in words if not (word_filter and word_filter.check(w))]

        theme = random.choice(self.themes())
        if time.monotonic() >= _offline_until:
            words = usable(self.fetch_theme(theme, tty))
            if len(words) >= MIN_WORDS:
                self.save_theme(theme, words)
                if any(w not in _recent for w in words):
                    return fresh([(w, theme) for w in words])
        saved = {t: usable(w) for t, w in self.saved_themes().items()}
        choices = [(w, t) for t, words in saved.items() if len(words) >= MIN_WORDS for w in words]
        return fresh(choices or [(w, "") for w in WORDS])

    def hints(self) -> bool:
        """Whether ? can give a theme: online, with no list of the station's own."""
        return bool(self.settings.get("online", True) and not self.settings.get("words"))

    def run(self, tty: Teletype) -> None:
        tty.line("HANGMAN. GUESS MY WORD ONE LETTER AT A TIME, OR TYPE THE WHOLE")
        tty.line(f"WORD IF YOU KNOW IT. {self.settings['max_misses']} MISSES AND YOU LOSE.")
        tty.line("? GIVES A HINT FOR A MISS. A BLANK LINE GIVES UP." if self.hints()
                 and not self.settings.get("show_theme") else "A BLANK LINE GIVES UP.")
        while True:
            if not self.play_one(tty):
                return
            if not play_again(tty, self.settings["idle_timeout"]):
                return

    def play_one(self, tty: Teletype) -> bool:
        """Play one game. Returns False if the visitor walked away."""
        word, theme = self.pick(tty)
        game = Hangman(word, self.settings["max_misses"])
        tty.newline()
        told = bool(theme and self.settings.get("show_theme"))
        if told:
            tty.line(f"A WORD ABOUT {theme}.")
        while not game.over:
            letters = "".join(m for m in game.misses if m != "*") or "NONE"
            prompt = f"{game.pattern()}   MISSES: {letters} ({game.misses_left} LEFT)   LETTER: "
            answer = tty.read_line(prompt, timeout=self.settings["idle_timeout"])
            if answer is None:
                tty.line(IDLE_MESSAGE)
                return False
            if not answer:
                tty.line(f"GIVING UP. THE WORD WAS {game.word}.")
                self.reveal(tty, theme, told)
                return True
            if answer.strip() == "?":
                if not theme:
                    tty.line("NO HINT FOR THIS ONE.")
                elif told:
                    tty.line(f"A WORD ABOUT {theme}.")
                else:
                    game.misses.append("*")
                    told = True
                    tty.line(f"A WORD ABOUT {theme}. THAT COSTS A MISS.")
                continue
            result = game.guess(answer)
            if result == "repeat":
                tty.line("ALREADY TRIED THAT ONE.")
            elif result == "invalid":
                tty.line("LETTERS ONLY, PLEASE.")
            elif result == "wrong_word":
                tty.line("NOT THE WORD. THAT COSTS A MISS.")

        if game.solved:
            tty.ring("win")
            tty.line(f"{game.pattern()}   YOU GOT IT WITH {plural(len(game.misses), 'MISS')}.")
        else:
            tty.line(f"OUT OF MISSES. THE WORD WAS {game.word}.")
            self.reveal(tty, theme, told)
        return True

    @staticmethod
    def reveal(tty: Teletype, theme: str, told: bool) -> None:
        if theme and not told:
            tty.line(f"IT WAS A WORD ABOUT {theme}.")
