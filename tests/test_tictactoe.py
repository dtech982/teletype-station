"""Tick-Tack-Toe against the machine."""

import copy
import random
import unittest
from functools import partial

from ttystation.baudot import BaudotCodec
from ttystation.config import DEFAULTS
from ttystation.programs.tictactoe import (TicTacToeProgram, board_lines, certificate, free,
                                           machine_move, play, read_square, winner)
from ttystation.terminal import Teletype

from .test_core import KeyboardLink


class GameTests(unittest.TestCase):
    def test_winner(self):
        self.assertEqual(winner("XXX      "), "X")
        self.assertEqual(winner("O   O   O"), "O")
        self.assertEqual(winner("XOXXOOOXX"), "DRAW")
        self.assertIsNone(winner("X        "))

    def test_perfect_never_loses(self):
        rng = random.Random(0)

        def games(board, x_to_move):
            result = winner(board)
            if result:
                yield result
                return
            if x_to_move:
                for i in free(board):
                    yield from games(play(board, i, "X"), False)
            else:
                yield from games(play(board, machine_move(board, "perfect", rng), "O"), True)

        for x_first in (True, False):
            results = set(games(" " * 9, x_first))
            self.assertNotIn("X", results)

    def test_always_takes_a_win(self):
        for _ in range(20):
            self.assertEqual(machine_move("OO XX    ", "easy"), 2)

    def test_board_and_squares(self):
        self.assertEqual(board_lines("X   O    "), ["  X : B : C", " ---:---:---", "  D : O : F",
                                                    " ---:---:---", "  G : H : I"])
        self.assertEqual([read_square(t) for t in ("a", " I ", "5", "J", "AB", "")],
                         [0, 8, 4, None, None, None])

    def test_certificate_fits_and_prints(self):
        for width in (40, 72):
            lines = certificate("ADA LOVELACE", "TELETYPE STATION", "SUN DEC 6 2026 1:41 AM", width)
            self.assertLessEqual(max(len(line) for line in lines), width)
            text = "\n".join(lines)
            self.assertIn("ADA LOVELACE", text)
            self.assertTrue(set(text) <= set(BaudotCodec().charset) | {"\n"})


class ProgramTests(unittest.TestCase):
    def run_program(self, typed, **settings):
        config = copy.deepcopy(DEFAULTS)
        config["tictactoe"].update(idle_timeout=1, **settings)
        link = KeyboardLink(typed)
        random.seed(2)
        TicTacToeProgram(config["tictactoe"], config, {}).run(Teletype(link, partial(BaudotCodec)))
        return BaudotCodec().decode(bytes(link.sent)).replace("\r", "")

    def test_perfect_machine_and_bad_input(self):
        out = self.run_program(["Z", "E", "E", "", "N"], skill="perfect")
        self.assertIn("TYPE ONE LETTER, A TO I.", out)
        self.assertIn("YOU TAKE E. THE MACHINE TAKES", out)
        self.assertIn("E IS TAKEN", out)
        self.assertIn("GIVING UP", out)
        self.assertNotIn("CERTIFICATE", out)

    def test_turns_alternate(self):
        out = self.run_program(["", "Y", "", "N"])
        self.assertIn("THE MACHINE GOES FIRST AND TAKES", out)

    def test_walked_away(self):
        out = self.run_program(["E"])
        self.assertIn("GAME OVER", out)


class WinTests(unittest.TestCase):
    """A visitor who wins gets the certificate (a machine that always errs)."""

    def test_certificate_after_a_win(self):
        from unittest import mock
        config = copy.deepcopy(DEFAULTS)
        config["tictactoe"]["idle_timeout"] = 1
        link = KeyboardLink(["A", "B", "C", "ADA", "N"])
        # The machine answers in the bottom row: G, H, I in turn (never blocking).
        replies = iter([6, 7, 8])
        with mock.patch("ttystation.programs.tictactoe.machine_move", lambda board, skill: next(replies)):
            TicTacToeProgram(config["tictactoe"], config, {}).run(Teletype(link, partial(BaudotCodec)))
        out = BaudotCodec().decode(bytes(link.sent)).replace("\r", "")
        self.assertIn("THREE IN A ROW. YOU BEAT THE MACHINE!", out)
        self.assertIn("CERTIFICATE OF VICTORY", out)
        self.assertIn("ADA", out.split("CERTIFICATE OF VICTORY")[1])
        self.assertIn("BEAT THE TELETYPE AT TICK-TACK-TOE", out)
        self.assertEqual(out.count("TEAR HERE"), 2)
