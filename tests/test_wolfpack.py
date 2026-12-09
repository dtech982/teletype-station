"""WOLFPACK: escort a convoy past hidden U-boats."""

import copy
import random
import unittest
from functools import partial
from unittest import mock

from ttystation.baudot import BaudotCodec
from ttystation.config import DEFAULTS
from ttystation.programs import wolfpack
from ttystation.programs.wolfpack import (HIT_DELAY, RELOAD, SIZE, Boat, Game, WolfpackProgram,
                                          chart, neighbors, reader, square_name, wording)
from ttystation.terminal import Teletype

from .test_core import KeyboardLink


def sq(name):
    return (int(name[1]) - 1) * SIZE + "ABCDEF".index(name[0])


def game_with(*boats, clocks=(8, 11), turns=16, seed=1):
    """A game with the U-boats where a test wants them."""
    game = Game(random.Random(seed), len(boats), turns)
    game.boats = [Boat(tuple(sq(s) for s in squares), clock)
                  for squares, clock in zip(boats, clocks)]
    return game


def kinds(events):
    return [e.kind for e in events]


class ReaderTests(unittest.TestCase):
    def test_forgiving_keys(self):
        read = reader("us")
        for typed in ("B4", "b4", " B 4 ", "BR", "?4", "?R", "4B", "4?"):
            self.assertEqual(read(typed), sq("B4"), typed)
        self.assertEqual(read("33"), sq("E3"))   # E3 with FIGS left on
        self.assertEqual(read("EE"), sq("E3"))   # E3 with FIGS forgotten
        self.assertEqual(read("-Q"), sq("A1"))
        self.assertEqual(read("FY"), sq("F6"))
        for typed in ("G1", "A7", "A0", "B", "B44", "", "?", "HELLO", "RB"):
            self.assertIsNone(read(typed), typed)

    def test_international_code(self):
        self.assertEqual(reader("ita2")("?4"), sq("B4"))


class BoardTests(unittest.TestCase):
    def test_u_boats_never_touch(self):
        for seed in range(300):
            game = Game(random.Random(seed))
            a, b = (set(boat.squares) for boat in game.boats)
            self.assertEqual(len(a), 2)
            self.assertFalse(a & b)
            self.assertFalse(set().union(*(neighbors(s) for s in a)) & b, seed)
            for boat in game.boats:
                first, second = sorted(boat.squares)
                self.assertIn(second - first, (1, SIZE))
                if second - first == 1:
                    self.assertEqual(first // SIZE, second // SIZE)   # no wrapping round

    def test_one_u_boat(self):
        self.assertEqual(len(Game(random.Random(1), u_boats=1).boats), 1)

    def test_asdic_contact_counts_corners_and_only_living_u_boats(self):
        game = game_with(("A1", "B1"), ("E5", "E6"))
        self.assertEqual(kinds(game.fire(sq("C2")))[0], "near")   # corner of B1
        self.assertEqual(kinds(game.fire(sq("C4")))[0], "miss")
        game.fire(sq("A1"))
        self.assertEqual(kinds(game.fire(sq("B1")))[0], "sunk")
        self.assertEqual(kinds(game.fire(sq("A2")))[0], "miss")   # next to a sunk one: nothing


class ClockTests(unittest.TestCase):
    def test_periscope_a_turn_before_the_torpedo(self):
        game = game_with(("A1", "B1"), clocks=(3,))
        self.assertEqual(kinds(game.fire(sq("F6"))), ["miss"])
        events = game.fire(sq("F5"))
        self.assertEqual(kinds(events), ["miss", "periscope"])
        self.assertEqual(events[1].row, 1)
        events = game.fire(sq("F4"))
        self.assertEqual(kinds(events), ["miss", "torpedo", "away"])
        self.assertEqual(len(game.ships_left()), 2)
        self.assertEqual(game.boats[0].clock, RELOAD)

    def test_a_hit_puts_it_off(self):
        game = game_with(("A1", "B1"), clocks=(3,))
        game.fire(sq("A1"))
        self.assertEqual(game.boats[0].clock, 3 + HIT_DELAY - 1)

    def test_slipping_away_keeps_clear_of_shots_and_the_other_u_boat(self):
        for seed in range(100):
            game = game_with(("A1", "B1"), ("E5", "E6"), clocks=(2, 50), seed=seed)
            game.fire(sq("A1"))                     # a hit: 2 + delay
            while "away" not in kinds(game.fire(next(s for s in range(36) if s not in game.fired
                                                    and s not in game.boats[0].squares
                                                    and s not in game.boats[1].squares))):
                pass
            moved = set(game.boats[0].squares)
            self.assertFalse(moved & set(game.fired), seed)
            self.assertFalse(moved & (set(game.boats[1].squares)
                                      | set().union(*(neighbors(s) for s in game.boats[1].squares))))
            self.assertEqual(game.boats[0].hits, set())

    def test_two_at_once_both_happen(self):
        game = game_with(("A1", "B1"), ("E5", "E6"), clocks=(1, 1))
        self.assertEqual(kinds(game.fire(sq("C4"))), ["miss", "torpedo", "away", "torpedo", "away"])
        self.assertEqual(len(game.ships_left()), 1)

    def test_the_last_ship_lost_ends_it(self):
        game = game_with(("A1", "B1"), clocks=(1,))
        game.ships[0].sunk = game.ships[1].sunk = True
        self.assertEqual(kinds(game.fire(sq("F6"))), ["miss", "torpedo", "lost"])
        self.assertTrue(game.over)


class EndingTests(unittest.TestCase):
    def test_into_port(self):
        game = game_with(("A1", "B1"), clocks=(99,), turns=6)
        countdown = [kinds(game.fire(sq(s)))[1:] for s in ("F6", "F5", "F4", "F3", "F2")]
        self.assertEqual(countdown, [[], [], ["port"], ["port"], ["port"]])   # 3 (half), then 2, 1
        self.assertEqual(kinds(game.fire(sq("F1"))), ["miss", "arrived"])
        self.assertTrue(game.over)
        self.assertEqual(game.grade(), "CONVOY INTACT. COMMENDATION.")

    def test_all_sunk(self):
        game = game_with(("A1", "B1"), ("E5", "E6"))
        game.fire(sq("A1"))
        self.assertEqual(game.fire(sq("B1"))[0].left, 1)
        game.fire(sq("E5"))
        self.assertEqual(kinds(game.fire(sq("E6"))), ["sunk", "all_sunk"])
        self.assertTrue(game.over)

    def test_grades_and_report(self):
        game = game_with(("A1", "B1"))
        for count, grade in ((0, "CONVOY INTACT. COMMENDATION."), (1, "CONVOY ARRIVES. WELL DONE."),
                             (2, "HEAVY LOSSES."), (3, "CONVOY LOST.")):
            for i, ship in enumerate(game.ships):
                ship.sunk = i < count
            self.assertEqual(game.grade(), grade)
        for i, ship in enumerate(game.ships):
            ship.sunk = i == 0
        report = "\n".join(game.report())
        self.assertIn(f"LOST: {game.ships[0].name}, {game.ships[0].cargo}.", report)
        self.assertIn(f"ARRIVED: {game.ships[1].name}, {game.ships[1].cargo}.", report)
        self.assertIn("U-BOATS SUNK 0 OF 1.", report)

    def test_chart(self):
        game = game_with(("A1", "B1"))
        game.fire(sq("A1"))
        game.fire(sq("C3"))
        self.assertEqual(chart(game)[:4], ["  A B C D E F", "1 X . . . . .", "2 . . . . . .",
                                           "3 . . - . . ."])


class ProgramTests(unittest.TestCase):
    def play(self, typed, boats=(("A1", "B1"), ("D5", "D6")), width=72, **settings):
        config = copy.deepcopy(DEFAULTS)
        config["wolfpack"].update(idle_timeout=1, **settings)
        link = KeyboardLink(typed)
        made = []

        def fixed(rng, u_boats, turns):
            game = game_with(*boats[:u_boats], turns=turns)
            made.append(game)
            return game

        with mock.patch.object(wolfpack, "Game", fixed):
            WolfpackProgram(config["wolfpack"], config, {}).run(
                Teletype(link, partial(BaudotCodec), width=width))
        self.game = made[0]
        return BaudotCodec().decode(bytes(link.sent)).replace("\r", "")

    def test_a_won_game(self):
        out = self.play(["C3", "?", "C3", "ZZ", "AQ", "?1", "5D", "D6", "N"])
        self.assertIn("2 U-BOATS ARE WAITING", " ".join(out.split()))
        self.assertIn("C3 MISS.", out)
        self.assertIn("3 . . - . . .", out)                    # the chart, on ?
        self.assertIn("ALREADY FIRED AT C3.", out)
        self.assertIn("A SQUARE FROM A1 TO F6, PLEASE.", out)
        self.assertIn("A1 HIT. U-BOAT DAMAGED.", out)     # typed AQ
        self.assertIn("B1 HIT. U-BOAT SUNK. ONE MORE OUT THERE.", out)   # typed ?1
        self.assertIn("D5 HIT.", out)                            # typed 5D, row first
        self.assertIn("THE LAST U-BOAT IS SUNK.", out)
        self.assertIn("SHOTS FIRED 5.", out)
        self.assertIn("CONVOY INTACT. COMMENDATION.", out)
        self.assertEqual(out.count("TEAR HERE"), 2)
        self.assertIn("PLAY AGAIN?", out)

    def test_printable_and_within_the_paper(self):
        for width in (72, 40):
            out = self.play(["C3", "C2", "?", "F6", "F5", "F4", "F3", "F2", "F1", "E1", "E2", "E3",
                             "B6", "A6", "A5", "A4", "A3", "N"], width=width)
            self.assertTrue(set(out) <= set(BaudotCodec().charset) | {"\n"})
            self.assertLessEqual(max(len(line) for line in out.split("\n")), width)

    def test_wording_of_everything_prints(self):
        game = game_with(("A1", "B1"))
        for kind in ("miss", "near", "hit", "sunk", "periscope", "torpedo", "away", "port",
                     "all_sunk", "arrived", "lost"):
            text = wording(wolfpack.Event(kind, sq("B4"), row=2, ship=game.ships[0], left=2), game)
            self.assertTrue(text)
            self.assertTrue(set(text) <= set(BaudotCodec().charset), kind)

    def test_lost(self):
        out = self.play(["C3", "C4", "C5", "C6", "E1", "E2", "E3", "F1", "F2", "F3", "F4", "F5",
                         "F6", "A3", "A4", "A5", "N"], boats=(("A1", "B1"),), u_boats=1, turns=30)
        self.assertIn("TORPEDO.", out)
        self.assertIn("THE U-BOAT DIVES AND SLIPS AWAY.", out)

    def test_give_up_and_walk_away(self):
        self.assertIn("THE ESCORT TURNS FOR HOME.", self.play(["", "N"]))
        self.assertIn("NO ANSWER", self.play([]))

    def test_no_report(self):
        out = self.play(["A1", "B1", "D5", "D6", "N"], report=False)
        self.assertNotIn("TEAR HERE", out)
        self.assertIn("CONVOY INTACT. COMMENDATION.", out)


def bot_game(seed, sloppy, u_boats=2):
    """A game played by a bot that uses every hint; sloppy: how often it
    fires at random instead, as a new visitor might."""
    game = Game(random.Random(seed), u_boats)
    rng = random.Random(seed + 99991)
    cleared, contacts, hits, row = set(), [], [], None
    while not game.over:
        unfired = [s for s in range(SIZE * SIZE) if s not in game.fired]
        choices = []
        if rng.random() >= sloppy:
            for h in hits:
                choices += [s for s in neighbors(h) if s in unfired
                            and (s // SIZE == h // SIZE or s % SIZE == h % SIZE)]
            if not choices and row:
                choices = [s for s in unfired if s // SIZE == row - 1 and s not in cleared]
            if not choices:
                choices = [s for c in contacts for s in neighbors(c) if s in unfired and s not in cleared]
            choices = choices or [s for s in unfired if s not in cleared]
        shot = rng.choice(choices or unfired)
        row = None
        for event in game.fire(shot):
            if event.kind == "miss":
                cleared |= neighbors(shot)
            elif event.kind == "near":
                contacts.append(shot)
            elif event.kind == "hit":
                hits.append(shot)
            elif event.kind == "sunk":
                hits, contacts = [h for h in hits if h not in neighbors(shot)], []
            elif event.kind == "periscope":
                row = event.row
            elif event.kind == "away":
                cleared, contacts, hits = set(), [], []
    return len(game.ships_left())


class BalanceTests(unittest.TestCase):
    """The clocks were tuned so that a visitor who plays sensibly mostly
    saves two or three ships, sometimes only one, and one who fires at
    random does badly. These keep them there."""

    def saved(self, sloppy, games=400):
        return [bot_game(seed, sloppy) for seed in range(games)]

    def test_a_visitor_mostly_saves_two_or_three(self):
        saved = self.saved(0.33)
        self.assertGreater(sum(s >= 2 for s in saved) / len(saved), 0.7)
        self.assertGreater(sum(s <= 1 for s in saved) / len(saved), 0.08)

    def test_firing_at_random_does_badly(self):
        saved = self.saved(1.0)
        self.assertLess(sum(s >= 2 for s in saved) / len(saved), 0.35)


if __name__ == "__main__":
    unittest.main()
