"""The machine guesses a number the visitor thinks of.

The visitor answers with letters only (H, L or Y), because digits need the
FIGS key on a Teletype keyboard. The machine prints its guesses in figures.

    I WILL FIND IT IN 7 GUESSES OR FEWER.
    GUESS 1: IS IT 50? H
    GUESS 2: IS IT 76? L
"""

from __future__ import annotations

import math
import random

from ..terminal import Teletype
from .base import Program
from .games import IDLE_MESSAGE, play_again, plural


class NumberGuesser:
    """Halves the range each turn. Picks either middle when two are equally
    good, so games do not always go the same way."""

    def __init__(self, low: int, high: int, rng: random.Random | None = None):
        self.low, self.high = low, high
        self.rng = rng or random.Random()
        self.guesses = 0
        self.current: int | None = None

    @staticmethod
    def max_guesses(low: int, high: int) -> int:
        return max(1, math.ceil(math.log2(high - low + 2)))

    @property
    def caught_fibbing(self) -> bool:
        return self.low > self.high

    def next_guess(self) -> int:
        span = self.low + self.high
        self.current = span // 2 if span % 2 == 0 else (span + self.rng.choice((0, 1))) // 2
        self.guesses += 1
        return self.current

    def higher(self) -> None:
        self.low = self.current + 1

    def lower(self) -> None:
        self.high = self.current - 1


class NumberGuessProgram(Program):
    key = "G"
    title = "THE MACHINE GUESSES YOUR NUMBER"

    def run(self, tty: Teletype) -> None:
        low, high = self.settings["low"], self.settings["high"]
        tty.line(f"THINK OF A WHOLE NUMBER FROM {low} TO {high}. DO NOT TELL ME.")
        tty.line(f"I WILL FIND IT IN {plural(NumberGuesser.max_guesses(low, high), 'GUESS')} OR FEWER.")
        tty.line("ANSWER EACH GUESS WITH H FOR HIGHER, L FOR LOWER OR Y FOR YES.")
        while True:
            if not self.play_one(tty, low, high):
                return
            if not play_again(tty, self.settings["idle_timeout"]):
                return
            tty.line("ALL RIGHT. THINK OF A NEW NUMBER.")

    def play_one(self, tty: Teletype, low: int, high: int) -> bool:
        """Play one game. Returns False if the visitor walked away."""
        game = NumberGuesser(low, high)
        tty.newline()
        while True:
            if game.caught_fibbing:
                tty.line("THOSE ANSWERS DO NOT ADD UP. I THINK SOMEBODY FIBBED.")
                return True
            guess = game.next_guess()
            while True:
                answer = tty.read_line(f"GUESS {game.guesses}: IS IT {guess}? ",
                                       timeout=self.settings["idle_timeout"])
                if answer is None:
                    tty.line(IDLE_MESSAGE)
                    return False
                letter = answer[:1]
                if letter in ("H", "L", "Y"):
                    break
                tty.line("PLEASE TYPE H, L OR Y.")
            if letter == "Y":
                tty.ring("win")
                tty.line(f"FOUND IT IN {plural(game.guesses, 'GUESS')}. THANK YOU FOR PLAYING.")
                return True
            if letter == "H":
                game.higher()
            else:
                game.lower()
