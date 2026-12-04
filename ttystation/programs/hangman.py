"""Hangman: the visitor guesses a word one letter at a time.

Each turn prints on one line, so a game uses little paper:

    - E - E - R - - -   MISSES: QZ (4 LEFT)   LETTER: A
"""

from __future__ import annotations

import random

from ..terminal import Teletype
from .base import Program
from .games import IDLE_MESSAGE, play_again, plural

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

    def run(self, tty: Teletype) -> None:
        tty.line("HANGMAN. GUESS MY WORD ONE LETTER AT A TIME, OR TYPE THE WHOLE")
        tty.line(f"WORD IF YOU KNOW IT. {self.settings['max_misses']} MISSES AND YOU LOSE.")
        tty.line("A BLANK LINE GIVES UP.")
        while True:
            if not self.play_one(tty):
                return
            if not play_again(tty, self.settings["idle_timeout"]):
                return

    def play_one(self, tty: Teletype) -> bool:
        """Play one game. Returns False if the visitor walked away."""
        game = Hangman(random.choice(self.words()), self.settings["max_misses"])
        tty.newline()
        while not game.over:
            letters = "".join(m for m in game.misses if m != "*") or "NONE"
            prompt = f"{game.pattern()}   MISSES: {letters} ({game.misses_left} LEFT)   LETTER: "
            answer = tty.read_line(prompt, timeout=self.settings["idle_timeout"])
            if answer is None:
                tty.line(IDLE_MESSAGE)
                return False
            if not answer:
                tty.line(f"GIVING UP. THE WORD WAS {game.word}.")
                return True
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
        return True
