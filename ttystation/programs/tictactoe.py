"""Tick-Tack-Toe against the machine.

The squares are letters, so no one needs the FIGS key:

      A : B : C
     ---:---:---
      D : E : F
     ---:---:---
      G : H : I

The visitor is X and the machine O; they take turns going first. The board
prints once a round, after both have moved, so a game is a few short lines.
The machine plays well but not perfectly ([tictactoe] skill): "easy" makes
plenty of mistakes, "fair" (the default) a few, "perfect" none, so with it
the best a visitor can do is a draw. Beat the machine and a certificate
prints between tear lines to take home.
"""

from __future__ import annotations

import random
from functools import lru_cache

from ..terminal import Teletype
from ..text import sanitize, stamp
from .base import Program
from .games import IDLE_MESSAGE, play_again

SQUARES = "ABCDEFGHI"
LINES = ((0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6))
# How often the machine plays a random square instead of its best one
# (it always takes a win that is there, and always blocks at "perfect").
MISTAKES = {"easy": 0.6, "fair": 0.25, "perfect": 0.0}


def winner(board: str) -> str | None:
    """X or O if one has three in a row, "DRAW" if the board is full, else None."""
    for a, b, c in LINES:
        if board[a] != " " and board[a] == board[b] == board[c]:
            return board[a]
    return "DRAW" if " " not in board else None


def free(board: str) -> list[int]:
    return [i for i, mark in enumerate(board) if mark == " "]


def play(board: str, square: int, mark: str) -> str:
    return board[:square] + mark + board[square + 1:]


@lru_cache(maxsize=None)
def score(board: str, to_move: str) -> int:
    """Minimax from O's side: +1 O wins, -1 X wins, 0 draw, with best play."""
    result = winner(board)
    if result == "O":
        return 1
    if result == "X":
        return -1
    if result == "DRAW":
        return 0
    other = "X" if to_move == "O" else "O"
    scores = [score(play(board, i, to_move), other) for i in free(board)]
    return max(scores) if to_move == "O" else min(scores)


def best_moves(board: str) -> list[int]:
    """O's best squares (all of them, so the machine does not always play alike)."""
    moves = free(board)
    scored = {i: score(play(board, i, "O"), "X") for i in moves}
    top = max(scored.values())
    return [i for i in moves if scored[i] == top]


def machine_move(board: str, skill: str, rng: random.Random = random) -> int:
    moves = free(board)
    for i in moves:  # a win on the board is never missed
        if winner(play(board, i, "O")) == "O":
            return i
    if rng.random() < MISTAKES.get(skill, MISTAKES["fair"]):
        return rng.choice(moves)
    return rng.choice(best_moves(board))


def board_lines(board: str) -> list[str]:
    """The board, with the letter of each free square in it."""
    cells = [mark if mark != " " else SQUARES[i] for i, mark in enumerate(board)]
    rows = [f"  {cells[r]} : {cells[r + 1]} : {cells[r + 2]}" for r in (0, 3, 6)]
    rule = " ---:---:---"
    return [rows[0], rule, rows[1], rule, rows[2]]


def read_square(answer: str) -> int | None:
    """A square from what was typed: a letter A to I, or a figure 1 to 9."""
    text = answer.strip().upper()
    if len(text) != 1:
        return None
    if text in SQUARES:
        return SQUARES.index(text)
    if text in "123456789":
        return int(text) - 1
    return None


def certificate(name: str, station: str, when: str, width: int) -> list[str]:
    """A certificate of victory, boxed in characters every Teletype prints."""
    inner = min(width, 56) - 4
    rows = ["CERTIFICATE OF VICTORY", "", "THIS IS TO CERTIFY THAT", "", name, "",
            "BEAT THE TELETYPE AT TICK-TACK-TOE", "", when, station]
    pad = " " * max(0, (width - inner - 4) // 2)
    top = pad + "." + "-" * (inner + 2) + "."
    bottom = pad + "'" + "-" * (inner + 2) + "'"
    return [top] + [pad + ": " + row[:inner].center(inner) + " :" for row in rows] + [bottom]


class TicTacToeProgram(Program):
    key = "O"
    title = "TICK-TACK-TOE"

    def run(self, tty: Teletype) -> None:
        tty.paragraph("TICK-TACK-TOE. YOU ARE X, THE MACHINE IS O. TYPE THE LETTER OF A SQUARE "
                      "TO TAKE IT. THREE IN A ROW WINS. A BLANK LINE GIVES UP.")
        you_first = True
        while True:
            result = self.play_one(tty, you_first)
            if result is None:
                return
            if result == "X" and self.settings.get("certificate", True):
                if not self.print_certificate(tty):
                    return
            if not play_again(tty, self.settings.get("idle_timeout", 300)):
                return
            you_first = not you_first

    def play_one(self, tty: Teletype, you_first: bool) -> str | None:
        """One game: X, O or DRAW, "" if given up, None if the visitor walked away."""
        skill = self.settings.get("skill", "fair")
        board = " " * 9
        tty.newline()
        if not you_first:
            board = play(board, machine_move(board, skill), "O")
            tty.line(f"THE MACHINE GOES FIRST AND TAKES {SQUARES[board.index('O')]}.")
        for line in board_lines(board):
            tty.line(line)
        while True:
            answer = tty.read_line("YOUR SQUARE: ", timeout=self.settings.get("idle_timeout", 300))
            if answer is None:
                tty.line(IDLE_MESSAGE)
                return None
            if not answer.strip():
                tty.line("GIVING UP. THE MACHINE WINS THIS ONE.")
                return ""
            square = read_square(answer)
            if square is None:
                tty.line("TYPE ONE LETTER, A TO I.")
                continue
            if board[square] != " ":
                tty.line(f"{SQUARES[square]} IS TAKEN. TRY ANOTHER.")
                continue
            board = play(board, square, "X")
            result = winner(board)
            if result is None:
                reply = machine_move(board, skill)
                board = play(board, reply, "O")
                tty.line(f"YOU TAKE {SQUARES[square]}. THE MACHINE TAKES {SQUARES[reply]}.")
                result = winner(board)
            tty.newline()
            for line in board_lines(board):
                tty.line(line)
            if result:
                tty.newline()
                if result == "X":
                    tty.ring("win")
                    tty.line("THREE IN A ROW. YOU BEAT THE MACHINE!")
                elif result == "O":
                    tty.line("THREE IN A ROW FOR THE MACHINE. BETTER LUCK NEXT TIME.")
                else:
                    tty.line("A DRAW: THE CAT'S GAME.")
                return result

    def print_certificate(self, tty: Teletype) -> bool:
        """Ask a name and print the certificate. False if the visitor walked away."""
        answer = tty.read_line("YOUR NAME FOR THE CERTIFICATE (CAR RET TO SKIP): ",
                               timeout=self.settings.get("idle_timeout", 300))
        if answer is None:
            return False
        name = " ".join(sanitize(answer.upper(), tty.charset).split())[:30]
        if not name:
            return True
        from ..wordfilter import from_settings
        word_filter = from_settings(self.config.get("telegram"))
        if word_filter and word_filter.check(name):
            name = "A WORTHY OPPONENT"
        tty.newline()
        tty.tear_top()
        for line in certificate(name, self.config["station"]["name"], stamp(), tty.width):
            tty.line(line.rstrip())
        tty.tear(self.settings.get("feed_lines", 6))
        tty.ring("done")
        return True
