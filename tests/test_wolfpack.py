"""WOLFPACK: escort a convoy past hidden U-boats."""

import copy
import random
import unittest
from datetime import date, timedelta
from functools import partial
from unittest import mock

from ttystation.baudot import BaudotCodec
from ttystation.config import DEFAULTS
from ttystation.programs import wolfpack
from ttystation.programs.wolfpack import (HIT_DELAY, RELOAD, ROUTES, SIZE, Boat, Convoy, Event,
                                          Game, Loss, Session, Ship, WolfpackProgram, chart,
                                          loss_entry, neighbors, next_convoy, reader, roll,
                                          needs_rescue, rescue_line, ship_line, totals,
                                          torpedo_line, wording)
from ttystation.terminal import Teletype

from .test_core import KeyboardLink

RealGame = Game
HX = next(r for r in ROUTES if r.series == "HX")
CHARSET = set(BaudotCodec().charset) | {"\n"}


def sq(name):
    return (int(name[1]) - 1) * SIZE + "ABCDEFGH".index(name[0])


def fixed_convoy(day=date(1942, 10, 12)):
    return Convoy(HX, 212, day, "NEW YORK", "LIVERPOOL",
                  [Ship("ARDMORE", "merchant", 5412, 47, "WHEAT"),
                   Ship("SILAS WHITCOMB", "liberty", 7176, 62, "STEEL"),
                   Ship("SILVER FERN", "tanker", 8102, 48, "FUEL OIL")])


def game_with(*boats, clocks=(12, 15, 18), turns=20, seed=1, gale=False):
    """A game with the U-boats where a test wants them."""
    game = RealGame(random.Random(seed), len(boats), fixed_convoy(), gale=gale, turns=turns)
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
        self.assertEqual(read("HI"), sq("H8"))   # I is 8
        self.assertEqual(read("#8"), sq("H8"))   # FIGS H is #
        self.assertEqual(read("&U"), sq("G7"))   # FIGS G is &, U is 7
        self.assertEqual(read("8H"), sq("H8"))
        for typed in ("I1", "A9", "A0", "B", "B44", "", "?", "HELLO", "RB"):
            self.assertIsNone(read(typed), typed)

    def test_international_code(self):
        self.assertEqual(reader("ita2")("?4"), sq("B4"))


class BoardTests(unittest.TestCase):
    def test_u_boats_never_touch(self):
        for seed in range(300):
            game = Game(random.Random(seed), 2)
            boats = [set(boat.squares) for boat in game.boats]
            self.assertEqual(sorted(len(b) for b in boats)[-2:], [2, 3])
            for i, a in enumerate(boats):
                for b in boats[i + 1:]:
                    self.assertFalse(a & b)
                    self.assertFalse(set().union(*(neighbors(s) for s in a)) & b, seed)
            for boat in game.boats:
                squares = sorted(boat.squares)
                step = squares[1] - squares[0]
                self.assertIn(step, (1, SIZE))
                if step == 1:
                    self.assertEqual(len({s // SIZE for s in squares}), 1)   # no wrapping round

    def test_how_many(self):
        convoy = fixed_convoy()
        self.assertEqual(len(Game(random.Random(1), 1, convoy).boats), 1)
        self.assertEqual(len(Game(random.Random(1), 3, convoy).boats), 3)
        arctic = Convoy(next(r for r in ROUTES if r.series == "PQ"), 16, date(1942, 6, 27),
                        "REYKJAVIK", "MURMANSK", fixed_convoy().ships)
        self.assertEqual(len(Game(random.Random(1), 2, arctic).boats), 3)   # one more off Norway

    def test_asdic_contact_counts_corners_and_only_living_u_boats(self):
        game = game_with(("A1", "B1"), ("E5", "E6"))
        self.assertEqual(kinds(game.fire(sq("C2")))[0], "near")   # corner of B1
        self.assertEqual(kinds(game.fire(sq("C4")))[0], "miss")
        game.fire(sq("A1"))
        self.assertEqual(kinds(game.fire(sq("B1")))[0], "sunk")
        self.assertEqual(kinds(game.fire(sq("A2")))[0], "miss")   # next to a sunk one: nothing

    def test_a_gale_hides_contacts(self):
        heard = [kinds(game_with(("A1", "B1"), gale=True, seed=s).fire(sq("C2")))[0]
                 for s in range(200)]
        self.assertTrue(60 < heard.count("near") < 140)
        self.assertEqual(set(heard), {"near", "miss"})


class ClockTests(unittest.TestCase):
    def test_periscope_a_turn_before_the_torpedo(self):
        game = game_with(("A1", "B1"), clocks=(3,))
        self.assertEqual(kinds(game.fire(sq("H8"))), ["miss"])
        events = game.fire(sq("H7"))
        self.assertEqual(kinds(events), ["miss", "periscope"])
        self.assertEqual(events[1].row, 1)
        events = game.fire(sq("H6"))
        self.assertEqual(kinds(events), ["miss", "torpedo", "away"])
        self.assertEqual(len(game.ships_left()), 2)
        self.assertEqual(game.boats[0].clock, RELOAD)
        ship = events[1].ship
        self.assertTrue(0 <= ship.dead <= ship.complement)
        self.assertEqual(game.losses[0].ship, ship)
        self.assertEqual(game.losses[0].convoy, "HX 212")

    def test_a_hit_puts_it_off(self):
        game = game_with(("A1", "B1"), clocks=(3,))
        game.fire(sq("A1"))
        self.assertEqual(game.boats[0].clock, 3 + HIT_DELAY - 1)

    def test_slipping_away_keeps_clear_of_shots_and_the_other_u_boat(self):
        for seed in range(100):
            game = game_with(("A1", "B1"), ("E5", "E6"), clocks=(2, 50), seed=seed)
            game.fire(sq("A1"))
            while "away" not in kinds(game.fire(next(
                    s for s in range(SIZE * SIZE) if s not in game.fired
                    and s not in game.boats[0].squares and s not in game.boats[1].squares))):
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
        self.assertEqual(kinds(game.fire(sq("H8"))), ["miss", "torpedo", "lost"])
        self.assertTrue(game.over)


class EndingTests(unittest.TestCase):
    def test_into_port(self):
        game = game_with(("A1", "B1"), clocks=(99,), turns=6)
        countdown = [kinds(game.fire(sq(s)))[1:] for s in ("H8", "H7", "H6", "H5", "H4")]
        self.assertEqual(countdown, [[], [], ["port"], ["port"], ["port"]])   # 3 (half), then 2, 1
        self.assertEqual(kinds(game.fire(sq("H3"))), ["miss", "arrived"])
        self.assertTrue(game.over)
        self.assertEqual(game.grade(), "CONVOY INTACT. COMMENDATION.")

    def test_all_sunk_is_recorded(self):
        game = game_with(("A1", "B1"), ("E5", "E6"))
        game.fire(sq("A1"))
        self.assertEqual(game.fire(sq("B1"))[0].left, 1)
        game.fire(sq("E5"))
        self.assertEqual(kinds(game.fire(sq("E6"))), ["sunk", "all_sunk"])
        self.assertTrue(game.over)
        boats = [loss.u_boat for loss in game.losses]
        self.assertEqual(len(boats), 2)
        for boat in boats:
            self.assertTrue(0 < boat.dead <= boat.crew)

    def test_grades(self):
        game = game_with(("A1", "B1"))
        for count, grade in ((0, "CONVOY INTACT. COMMENDATION."), (1, "CONVOY ARRIVES. WELL DONE."),
                             (2, "HEAVY LOSSES."), (3, "CONVOY LOST.")):
            for i, ship in enumerate(game.ships):
                ship.sunk = i < count
            self.assertEqual(game.grade(), grade)
        game.ships[0].kind = "troopship"
        game.ships[0].sunk, game.ships[1].sunk, game.ships[2].sunk = True, False, False
        self.assertEqual(game.grade(), "HEAVY LOSSES.")   # whatever else got in

    def test_signal(self):
        game = game_with(("A1", "B1"))
        game.fire(sq("C3"))
        day, text = game.signal()                       # not over: turned for home
        self.assertEqual(day, date(1942, 10, 13))       # the turn after the shot
        self.assertEqual(text, "CONVOY HX 212: THE ESCORT TURNED FOR HOME. "
                               "U-BOATS SUNK 0 OF 1, 1 SHOT.")
        game.over = True
        game.ships[0].sunk, game.ships[0].dead = True, 31
        day, text = game.signal()
        self.assertEqual(day, date(1942, 10, 26))       # sailed Oct 12, 14 days
        self.assertEqual(text, "CONVOY HX 212 ARRIVED LIVERPOOL, 2 OF 3 SHIPS. "
                               "U-BOATS SUNK 0 OF 1, 1 SHOT. CONVOY ARRIVES. WELL DONE.")
        for ship in game.ships:
            ship.sunk = True
        game.losses.append(Loss(date(1942, 10, 19), "HX 212", ship=game.ships[2]))
        self.assertEqual(game.signal(), (date(1942, 10, 19), "CONVOY HX 212 LOST. "
                                         "U-BOATS SUNK 0 OF 1, 1 SHOT."))

    def test_chart(self):
        game = game_with(("A1", "B1"))
        game.fire(sq("A1"))
        game.fire(sq("C3"))
        game.fire(sq("C2"))
        self.assertEqual(chart(game)[:4], ["  A B C D E F G H", "1 X . . . . . . .",
                                           "2 . . O . . . . .", "3 . . - . . . . ."])


class RecordTests(unittest.TestCase):
    def test_how_losses_are_written(self):
        convoy = fixed_convoy()
        ardmore, whitcomb, _ = convoy.ships
        ardmore.dead = 31
        whitcomb.dead, whitcomb.cargo = 62, "IN BALLAST"
        boat = Boat((0, 1), 0, type="VIIC", crew=48, dead=42)
        sunk = Boat((0, 1), 0, type="IXC", crew=52, dead=52)
        day = date(1942, 10, 14)
        self.assertEqual(loss_entry(Loss(day, "HX 212", ship=ardmore)),
                         "STEAM MERCHANT ARDMORE (5,412T), CONVOY HX 212, SUNK BY U-BOAT, "
                         "NORTH ATLANTIC. CARGO WHEAT. COMPLEMENT 47 (31 DEAD AND 16 SURVIVORS).")
        self.assertEqual(loss_entry(Loss(day, "ON 139", ship=whitcomb)),
                         "LIBERTY SHIP SILAS WHITCOMB (7,176T), CONVOY ON 139, SUNK BY U-BOAT, "
                         "NORTH ATLANTIC. IN BALLAST. COMPLEMENT 62 (62 DEAD). LOST WITH ALL HANDS.")
        self.assertEqual(loss_entry(Loss(day, "HX 212", u_boat=boat)),
                         "U-BOAT, TYPE VIIC, CONVOY HX 212. 42 DEAD, 6 SURVIVORS.")
        self.assertEqual(loss_entry(Loss(day, "JW 53", u_boat=sunk, arctic=True)),
                         "U-BOAT, TYPE IXC, CONVOY JW 53. 52 DEAD, ALL HANDS.")
        whitcomb.cargo = "TANKS"
        self.assertIn("ARCTIC OCEAN", loss_entry(Loss(day, "JW 53", ship=whitcomb, arctic=True)))

    def test_the_roll(self):
        self.assertEqual(roll([]), [])
        convoy = fixed_convoy()
        convoy.ships[0].dead = 31
        boat = Boat((0, 1), 0, crew=48, dead=48)
        rows = roll([Loss(date(1942, 10, 14), "HX 212", ship=convoy.ships[0]),
                     Loss(date(1942, 10, 15), "HX 212", u_boat=boat)])
        text = [entry for _, entry in rows]
        self.assertEqual(text[0], "SHIPS LOST THIS SESSION")
        self.assertEqual(rows[1][0], "OCT 14 1942")
        march = roll([Loss(date(1944, 3, 8), "ON 206", ship=convoy.ships[0])])
        self.assertEqual(march[1][0], "MAR  8 1944")   # a column that lines up
        self.assertIn("U-BOATS SUNK THIS SESSION", text)
        self.assertIn("THIS SESSION: 1 SHIP LOST, 31 LIVES. 1 U-BOAT SUNK, 48 LIVES.", text)
        self.assertEqual(text[-1], "THEY HAVE NO GRAVE BUT THE SEA.")
        only_boats = [entry for _, entry in roll([Loss(date(1942, 10, 15), "HX 212", u_boat=boat)])]
        self.assertNotIn("THEY HAVE NO GRAVE BUT THE SEA.", only_boats)

    def test_ship_lines(self):
        ship = Ship("AVALON STAR", "troopship", 15000, 2350, "TROOPS")
        self.assertEqual(ship_line(ship), "AVALON STAR, TROOPSHIP, 15,000 TONS: 2,350 TROOPS AND CREW.")
        ship = Ship("ARDMORE", "merchant", 5412, 47, "IN BALLAST", came_with="ON 139")
        self.assertEqual(ship_line(ship), "ARDMORE, STEAM MERCHANT, 5,412 TONS: IN BALLAST. "
                                          "47 ABOARD. IN WITH ON 139 LAST TIME.")

    def test_torpedo_lines(self):
        ship = Ship("AVALON STAR", "troopship", 15000, 2350, "TROOPS", sunk=True, dead=412)
        self.assertEqual(torpedo_line(ship),
                         "TORPEDO. AVALON STAR IS SINKING WITH 2,350 ABOARD. MEN IN THE WATER.")
        self.assertTrue(needs_rescue(ship))
        ship = Ship("ARDMORE", "merchant", 5412, 47, "IN BALLAST", sunk=True, dead=47)
        self.assertEqual(torpedo_line(ship), "TORPEDO. ARDMORE GOES DOWN. LOST WITH ALL HANDS, 47 MEN.")
        self.assertFalse(needs_rescue(ship))                    # no one to stop for
        ship = Ship("ARDMORE", "merchant", 5412, 47, "WHEAT", sunk=True, dead=12)
        self.assertEqual(torpedo_line(ship), "TORPEDO. ARDMORE GOES DOWN WITH HER WHEAT. MEN IN THE WATER.")

    def test_rescue_lines(self):
        ship = Ship("ARDMORE", "merchant", 5412, 47, "WHEAT", sunk=True, dead=31, rescued=False)
        self.assertEqual(rescue_line(ship, 0), "THE ESCORT STEAMS ON. 31 OF 47 ARE LOST.")
        ship.rescued, ship.dead = True, 1
        self.assertEqual(rescue_line(ship, 30), "THE ESCORT STOPS AND PICKS UP 30. 1 OF 47 IS LOST.")
        ship.dead = 0
        self.assertEqual(rescue_line(ship, 31), "THE ESCORT STOPS AND PICKS UP 31. ALL 47 ARE SAVED.")

    def test_one_survivor_one_life(self):
        day = date(1942, 10, 14)
        ship = Ship("ARDMORE", "merchant", 5412, 47, "WHEAT", sunk=True, dead=46, rescued=True)
        entry = loss_entry(Loss(day, "HX 212", ship=ship))
        self.assertIn("COMPLEMENT 47 (46 DEAD AND 1 SURVIVOR). SURVIVORS PICKED UP BY THE ESCORT.",
                      entry)
        ship.rescued = False
        self.assertTrue(loss_entry(Loss(day, "HX 212", ship=ship)).endswith(
            "NO ATTEMPT WAS MADE TO PICK UP SURVIVORS."))
        boat = Boat((0, 1), 0, crew=48, dead=47)
        self.assertTrue(loss_entry(Loss(day, "HX 212", u_boat=boat)).endswith("47 DEAD, 1 SURVIVOR."))
        one = Ship("SILVER FERN", "tanker", 8102, 48, "FUEL OIL", sunk=True, dead=1)
        self.assertIn("1 SHIP LOST, 1 LIFE. 1 U-BOAT SUNK, 47 LIVES.",
                      totals([Loss(day, "HX 212", ship=one), Loss(day, "HX 212", u_boat=boat)]))


class RescueTests(unittest.TestCase):
    def test_standing_by_saves_lives_and_costs_a_turn(self):
        game = game_with(("A1", "B1"), ("D5", "D6"))
        ship = game.ships[0]
        game.sink(ship)
        ship.dead = 40
        clocks, turns = [b.clock for b in game.boats], game.turns_left
        self.assertTrue(needs_rescue(ship))
        game.stand_by(ship)
        self.assertTrue(ship.rescued)
        self.assertLess(ship.dead, 40)
        self.assertGreater(ship.dead, 0)
        self.assertEqual(game.turns_left, turns - 1)
        self.assertEqual([b.clock for b in game.boats], [c - 1 for c in clocks])
        self.assertEqual(len(game.fired), 0)                    # no shot
        self.assertFalse(needs_rescue(ship))

    def test_steaming_on(self):
        game = game_with(("A1", "B1"))
        ship = game.ships[1]
        game.sink(ship)
        dead, turns = ship.dead, game.turns_left
        game.steam_on(ship)
        self.assertIs(ship.rescued, False)
        self.assertEqual((ship.dead, game.turns_left), (dead, turns))


class EscalationTests(unittest.TestCase):
    def game(self, level, u_boats=2, arctic=False):
        convoy = fixed_convoy()
        if arctic:
            convoy.route = next(r for r in ROUTES if r.arctic)
        return RealGame(random.Random(1), u_boats, convoy, gale=False, level=level)

    def test_each_convoy_harder(self):
        self.assertEqual([b.clock for b in self.game(0).boats], [12, 15])
        self.assertEqual([b.clock for b in self.game(1).boats], [12, 15])
        self.assertEqual([b.clock for b in self.game(2).boats], [11, 14])
        self.assertEqual([b.clock for b in self.game(5).boats], [10, 13])
        self.assertEqual([b.clock for b in self.game(6).boats], [9, 12, 15])   # a third U-boat
        self.assertEqual([b.clock for b in self.game(20).boats], [8, 11, 14])  # and no faster
        self.assertEqual(len(self.game(20, u_boats=3).boats), 3)
        self.assertEqual(len(self.game(6, arctic=True).boats), 3)

    def test_a_careful_player_lasts_a_while(self):
        lost = [sum(bot_game(seed, 0.1, level=level) == 0 for seed in range(200)) / 200
                for level in (0, 3, 7)]
        self.assertLess(lost[0], 0.02)
        self.assertLess(lost[1], 0.08)
        self.assertGreater(lost[2], 0.15)            # sooner or later, a convoy is lost


class SessionTests(unittest.TestCase):
    def test_convoys_fit_their_date(self):
        for seed in range(400):
            session = Session(random.Random(seed))
            for _ in range(6):
                convoy = next_convoy(session)
                route, day = convoy.route, convoy.sailed
                self.assertTrue(route.first <= day <= route.last, (route.series, day))
                self.assertTrue(route.first_number <= convoy.number <= route.last_number)
                self.assertEqual(len(convoy.ships), 3)
                for ship in convoy.ships:
                    if ship.kind == "liberty":
                        self.assertGreaterEqual(day, date(1942, 3, 1))
                    if ship.kind == "victory":
                        self.assertGreaterEqual(day, date(1944, 6, 1))
                    if ship.kind == "troopship":
                        self.assertEqual(route.series, "AT")
                    if not route.eastbound and ship.kind == "tanker":
                        self.assertEqual(ship.cargo, "IN BALLAST")
                if route.series in ("HX", "SC"):
                    self.assertEqual(convoy.port, "LIVERPOOL")
                    self.assertEqual(convoy.origin, "NEW YORK" if day >= date(1942, 9, 15)
                                     else "HALIFAX")
                if route.series in ("ON", "ONS"):
                    self.assertEqual(convoy.origin, "LIVERPOOL")
                if session.at:
                    self.assertEqual(route.start, session.at)       # from where the last arrived
                    self.assertGreater(day, last.sailed + timedelta(days=last.route.days))
                last = convoy
                session.next_sailing(convoy)
                if session.war_over:
                    break

    def test_now_and_then_a_rare_convoy(self):
        series = set()
        for seed in range(600):
            session = Session(random.Random(seed))
            series.add(next_convoy(session).route.series)
        self.assertEqual(series, {"HX", "SC", "ON", "ONS", "PQ", "JW", "AT"})

    def test_home_from_russia(self):
        session = Session(random.Random(1))
        session.day, session.at = date(1943, 2, 1), "RUSSIA"
        convoy = next_convoy(session)
        self.assertEqual((convoy.route.series, convoy.origin, convoy.port),
                         ("RA", "KOLA INLET", "LOCH EWE"))

    def test_the_sunk_never_sail_again_and_the_arrived_may(self):
        program = WolfpackProgram({}, {"station": {"name": "X"}}, {})
        session = Session(random.Random(7))
        sunk, came_back = set(), 0
        for _ in range(40):
            convoy = next_convoy(session)
            names = {s.name for s in convoy.ships}
            self.assertFalse(names & sunk, names & sunk)
            came_back += any(s.came_with for s in convoy.ships)
            game = Game(session.rng, 2, convoy, gale=False)
            game.sink(convoy.ships[0])
            sunk.add(convoy.ships[0].name)
            game.over = True
            program.record(session, game)
            session.next_sailing(convoy)
            session.day = min(session.day, date(1945, 4, 1))
        self.assertGreater(came_back, 3)
        self.assertEqual(len(sunk), 40)   # spare EMPIRE names when a type runs out


class ProgramTests(unittest.TestCase):
    def play(self, typed, boats=(("A1", "B1"), ("D5", "D6")), width=72, start=None,
             clocks=(12, 15, 18), **settings):
        config = copy.deepcopy(DEFAULTS)
        config["wolfpack"].update(idle_timeout=1, **settings)
        link = KeyboardLink(typed)
        self.games = []

        def fixed(rng, u_boats, convoy, gale=None, turns=0, level=0):
            game = game_with(*boats[:u_boats], clocks=clocks, turns=turns or 20)
            self.games.append(game)
            return game

        def session(rng):
            made = Session(random.Random(3))
            made.day = start or date(1942, 10, 12)
            return made

        with mock.patch.object(wolfpack, "Game", fixed), \
                mock.patch.object(wolfpack, "Session", session), \
                mock.patch.object(wolfpack, "next_convoy", lambda s: fixed_convoy(s.day)):
            WolfpackProgram(config["wolfpack"], config, {}).run(
                Teletype(link, partial(BaudotCodec), width=width))
        return BaudotCodec().decode(bytes(link.sent)).replace("\r", "")

    def test_a_won_game(self):
        out = self.play(["C3", "M", "C3", "ZZ", "AQ", "?1", "5D", "D6", "N"])
        flat = " ".join(out.split())
        self.assertIn("WOLFPACK. OCT 12 1942. CONVOY HX 212, NEW YORK TO LIVERPOOL AT 9 KNOTS", flat)
        self.assertIn("ARDMORE, STEAM MERCHANT, 5,412 TONS: WHEAT. 47 ABOARD.", flat)
        self.assertIn("TWO U-BOATS ARE WAITING. WEATHER: FAIR.", flat)
        self.assertIn("C3 MISS.", out)
        self.assertIn("3 . . - . . . . .", out)                 # the chart, on M
        self.assertIn("ALREADY FIRED AT C3.", out)
        self.assertIn("A SQUARE FROM A1 TO H8, PLEASE.", out)
        self.assertIn("A1 HIT. U-BOAT DAMAGED.", out)            # typed AQ
        self.assertIn("B1 HIT. U-BOAT SUNK. ONE MORE OUT THERE.", out)   # typed ?1
        self.assertIn("D5 HIT.", out)                            # typed 5D, row first
        self.assertIn("THE LAST U-BOAT IS SUNK.", out)
        self.assertIn("SO FAR: 0 SHIPS LOST, 0 LIVES. 2 U-BOATS SUNK,", " ".join(out.split()))
        self.assertIn("CONVOY INTACT. COMMENDATION.", out)
        games, record = out.split("CONTINUE?")                  # N: the record, to take home
        self.assertNotIn("TEAR HERE", games)                      # nothing torn off between
        self.assertIn("RECORD OF THE ESCORT", record)
        self.assertIn("OCT 12 1942 TO OCT 26 1942, 1 CONVOY", record)
        self.assertIn("SIGNALS TO ADMIRALTY", record)
        self.assertIn("OCT 26 1942  CONVOY HX 212 ARRIVED LIVERPOOL, 3 OF 3 SHIPS.", record)
        self.assertIn("2 OF 2, 5 SHOTS. CONVOY INTACT. COMMENDATION.", record)
        self.assertIn("U-BOATS SUNK THIS SESSION", record)
        self.assertIn("U-BOAT, TYPE VIIC, CONVOY HX 212. 48 DEAD, ALL HANDS.", record)
        self.assertNotIn("SHIPS LOST THIS SESSION", record)
        self.assertIn("TELETYPE STATION", record)                 # the stamp
        self.assertEqual(record.count("TEAR HERE"), 2)

    def test_the_record_only_at_the_end(self):
        moves = ["A1", "B1", "D5", "D6"]
        out = self.play(moves + ["Y"] + moves + ["N"])
        self.assertEqual(out.count("FIRE AT A SQUARE, A1 TO H8"), 1)       # first game only
        games, record = out.rsplit("CONTINUE?", 1)
        self.assertNotIn("U-BOAT, TYPE", games)                            # only a line between
        self.assertIn("SO FAR: 0 SHIPS LOST, 0 LIVES. 4 U-BOATS SUNK,", " ".join(games.split()))
        self.assertEqual(record.count("U-BOAT, TYPE"), 4)                  # both games' kills
        self.assertIn("2 CONVOYS", record)
        self.assertEqual(record.count("ARRIVED LIVERPOOL"), 2)            # a signal each
        self.assertEqual(out.count("TEAR HERE"), 2)                        # one keepsake

    def test_no_record_for_an_empty_room(self):
        out = self.play(["A1", "B1", "D5", "D6"])                          # no answer to PLAY AGAIN
        self.assertNotIn("RECORD OF THE ESCORT", out)

    def test_printable_and_within_the_paper(self):
        shots = ["C3", "C2", "M", "H8", "H7", "H6", "H5", "H4", "H3", "H2", "H1", "G1", "G2",
                 "MAYBE", "Y", "G3", "B6", "N", "A6", "A5", "A4", "A3", "F8", "E8", "N"]
        for width in (72, 40):
            out = self.play(shots, width=width)
            self.assertIn("TORPEDO.", out)
            flat = " ".join(out.split())
            self.assertIn("THE ESCORT STOPS AND PICKS UP", flat)          # Y, after asking twice
            self.assertEqual(out.count("STOP FOR SURVIVORS?"), 3)
            self.assertIn("THE ESCORT STEAMS ON.", flat)                  # N
            self.assertIn("SURVIVORS PICKED UP BY THE ESCORT.", flat)     # and the record says so
            self.assertIn("NO ATTEMPT WAS MADE TO PICK UP SURVIVORS.", flat)
            self.assertIn("SHIPS LOST THIS SESSION", out.split("CONTINUE?")[1])
            self.assertIn("THEY HAVE NO GRAVE BUT THE SEA.", out)
            self.assertTrue(set(out) <= CHARSET | {"\a"})
            self.assertLessEqual(max(len(line) for line in out.split("\n")), width)

    def test_wording_of_everything_prints(self):
        game = game_with(("A1", "B1"))
        for kind in ("miss", "near", "hit", "sunk", "periscope", "torpedo", "away", "port",
                     "all_sunk", "arrived", "lost"):
            text = wording(Event(kind, sq("B4"), row=2, ship=game.ships[0], left=2), game)
            self.assertTrue(text)
            self.assertTrue(set(text) <= CHARSET, kind)
        for names in wolfpack.NAMES.values():
            for name in names:
                self.assertTrue(set(name) <= CHARSET, name)

    def test_give_up_and_walk_away(self):
        out = self.play(["", "N"])
        self.assertIn("THE ESCORT TURNS FOR HOME.", out)
        self.assertIn("THE CONVOY SAILS ON WITHOUT YOU.", out)
        self.assertNotIn("TEAR HERE", out)
        self.assertIn("NO ANSWER", self.play([]))

    def test_report_or_roll_alone(self):
        moves = ["A1", "B1", "D5", "D6", "N"]
        record = self.play(moves, report=False).split("CONTINUE?")[1]
        self.assertNotIn("SIGNALS TO ADMIRALTY", record)
        self.assertIn("U-BOATS SUNK THIS SESSION", record)
        record = self.play(moves, roll=False).split("CONTINUE?")[1]
        self.assertIn("SIGNALS TO ADMIRALTY", record)
        self.assertNotIn("U-BOATS SUNK THIS SESSION", record)

    def test_no_report_no_roll(self):
        out = self.play(["A1", "B1", "D5", "D6", "N"], report=False, roll=False)
        self.assertNotIn("TEAR HERE", out)
        self.assertNotIn("SO FAR", out)
        self.assertNotIn("RECORD OF THE ESCORT", out)
        self.assertIn("CONVOY INTACT. COMMENDATION.", out)

    def test_a_lost_convoy_ends_the_session(self):
        shots = [f"{c}{r}" for c in "CEGH" for r in range(1, 9)]
        out = self.play([x for shot in shots for x in (shot, "N")], clocks=(1, 2))
        self.assertIn("THE CONVOY IS LOST.", out)
        self.assertIn("CONVOY LOST.", out)
        self.assertIn("THE ADMIRALTY RELIEVES YOU OF COMMAND.", out)
        self.assertNotIn("CONTINUE?", out)
        record = " ".join(out.split("RELIEVES YOU OF COMMAND.")[1].split())
        self.assertIn("CONVOY HX 212 LOST.", record)
        self.assertEqual(record.count("SUNK BY U-BOAT"), 3)

    def test_the_war_ends(self):
        out = self.play(["A1", "B1", "D5", "D6"], start=date(1945, 4, 25))   # back in May 9 at the earliest, next sailing May 12
        self.assertIn("MAY 8 1945. THE WAR IN EUROPE IS OVER.", " ".join(out.split()))
        self.assertNotIn("CONTINUE?", out)
        self.assertIn("RECORD OF THE ESCORT", out)


def bot_game(seed, sloppy, u_boats=2, level=0):
    """A game played by a bot that uses every hint; sloppy: how often it
    fires at random instead, as a new visitor might. It never stops for
    survivors."""
    game = Game(random.Random(seed), u_boats, level=level)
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
                boat = next(b for b in game.boats if shot in b.squares)
                hits, contacts = [h for h in hits if h not in boat.squares], []
            elif event.kind == "periscope":
                row = event.row
            elif event.kind == "away":
                cleared, contacts, hits = set(), [], []
            elif event.kind == "torpedo" and needs_rescue(event.ship):
                game.steam_on(event.ship)
    return len(game.ships_left())


class BalanceTests(unittest.TestCase):
    """The clocks were tuned so that a visitor who plays sensibly mostly
    saves two or three ships, sometimes only one, and one who fires at
    random does badly. These keep them there."""

    def saved(self, sloppy, games=400):
        return [bot_game(seed, sloppy) for seed in range(games)]

    def test_a_visitor_mostly_saves_two_or_three(self):
        saved = self.saved(0.33)
        self.assertGreater(sum(s >= 2 for s in saved) / len(saved), 0.72)
        self.assertGreater(sum(s <= 1 for s in saved) / len(saved), 0.08)

    def test_firing_at_random_does_badly(self):
        saved = self.saved(1.0)
        self.assertLess(sum(s >= 2 for s in saved) / len(saved), 0.3)


if __name__ == "__main__":
    unittest.main()
