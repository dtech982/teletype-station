"""THE 1929 STOCK MARKET: a week on the ticker, then the crash."""

import copy
import random
import unittest
from functools import partial

from ttystation.baudot import BaudotCodec
from ttystation.config import DEFAULTS
from ttystation.programs import ticker
from ttystation.programs.ticker import (NEWS, NOON, SELL_OFF_NEWS, Account, Market, TickerProgram,
                                        ending, money, prices_for_game, statement, tape)
from ttystation.terminal import Teletype

from .test_core import KeyboardLink

# Friday, Mon 21, Tue 22, Wed 23, Thu noon, Thu close, Mon 28, Tue 29
FIXED = Market({"GM": [64, 66, 68, 70, 60, 68, 59, 51],
                "RCA": [94, 99, 102, 105, 82, 100, 85, 72],
                "X": [228, 232, 236, 240, 205, 236, 206, 180]},
               list(NEWS), {1: "A TIP FROM YOUR BARBER: RADIO CORPORATION IS GOING UP."})


class MarketTests(unittest.TestCase):
    def test_prices_keep_the_shape_of_the_week(self):
        sell_offs = 0
        for seed in range(200):
            market = prices_for_game(random.Random(seed))
            self.assertEqual(len(market.news), 7)
            self.assertEqual(len(market.tips), 1)
            sell_offs += market.news[2] == SELL_OFF_NEWS
            for symbol, path in market.prices.items():
                self.assertEqual(len(path), 8)
                self.assertLess(path[4], path[3] * 0.9, symbol)    # panic at noon
                self.assertGreater(path[5], path[4], symbol)       # the bankers buy
                self.assertLess(path[6], path[5] * 0.92, symbol)   # Black Monday
                self.assertLess(path[7], path[6] * 0.92, symbol)   # Black Tuesday
        self.assertTrue(50 < sell_offs < 150)

    def test_no_sure_thing(self):
        """No plan of buying and selling wins every game."""
        for buy, sell in ((1, 2), (1, 3), (2, 3)):
            results = set()
            for seed in range(300):
                market = prices_for_game(random.Random(seed))
                account = Account(margin=True)
                account.buy("RCA", market.prices["RCA"][buy])
                called = any(account.called(market.at(s)) for s in range(buy + 1, sell + 1))
                results.add(not called and account.worth(market.at(sell)) > 1500)
            self.assertEqual(results, {True, False}, (buy, sell))

    def test_tape(self):
        self.assertEqual(tape(1, FIXED.prices), "MON OCT 21   GM 66 UP 2   RCA 99 UP 5   X 232 UP 4")
        self.assertIn("THU OCT 24 NOON   GM 60 DN 10", tape(NOON, FIXED.prices))
        self.assertIn("RCA 72 DN 13", tape(7, FIXED.prices))

    def test_buying_on_margin_and_selling(self):
        account = Account(margin=True)
        self.assertEqual(account.buy("RCA", 100), 100)
        self.assertEqual((account.cash, account.loan), (0, 9000))
        self.assertEqual(account.worth({"RCA": 110, "GM": 0, "X": 0}), 2000)
        account.sell_all({"RCA": 110, "GM": 0, "X": 0})
        self.assertEqual((account.cash, account.loan, account.shares), (2000, 0, {}))
        self.assertEqual(Account().buy("X", 2000), 0)

    def test_the_broker_calls_when_the_cushion_is_gone(self):
        account = Account(margin=True)
        account.buy("RCA", 100)                          # 1,000 down on 10,000
        self.assertFalse(account.called({"RCA": 96}))    # 600 left on 9,600: over 5 percent
        self.assertTrue(account.called({"RCA": 94}))     # 400 left on 9,400: under
        self.assertFalse(Account().called({"RCA": 1}))   # no loan, no call

    def test_endings(self):
        crash = FIXED.at(7)
        owe = Account(margin=True)
        owe.buy("RCA", 100)
        owe.sell_all(crash)
        self.assertEqual(ending(owe, crash, True)[0], "MARGIN CALL")
        self.assertIn("STILL OWE", ending(owe, crash, True)[1][0])
        self.assertEqual(ending(Account(cash=2600), crash, False)[0], "A FORTUNE")
        self.assertEqual(ending(Account(cash=1100), crash, False)[0], "OUT IN TIME")
        self.assertEqual(ending(Account(), crash, False)[0], "SAFE IN THE MATTRESS")
        self.assertEqual(ending(Account(bought=True), crash, False)[0], "BROKE EVEN")
        holder = Account()
        holder.buy("RCA", 100)
        title, notes = ending(holder, crash, False)
        self.assertEqual(title, "STILL HOLDING")
        self.assertIn("BY 1932", notes[0])

    def test_statement_fits_and_prints(self):
        for width in (40, 72):
            lines = statement("MARGIN CALL", -3080, ["A NOTE."], width, "OCTOBER 24, 1929")
            self.assertLessEqual(max(len(line) for line in lines), width)
            text = "\n".join(lines)
            self.assertIn(money(-3080), text)
            self.assertIn("OCTOBER 24, 1929", text)
            self.assertTrue(set(text) <= set(BaudotCodec().charset) | {"\n"})


class ProgramTests(unittest.TestCase):
    def play(self, typed):
        config = copy.deepcopy(DEFAULTS)
        config["ticker"]["idle_timeout"] = 1
        link = KeyboardLink(typed)
        real = ticker.prices_for_game
        ticker.prices_for_game = lambda rng: copy.deepcopy(FIXED)
        try:
            TickerProgram(config["ticker"], config, {}).run(Teletype(link, partial(BaudotCodec)))
        finally:
            ticker.prices_for_game = real
        return BaudotCodec().decode(bytes(link.sent)).replace("\r", "")

    def test_margin_call_at_thursday_noon(self):
        out = self.play(["Y", "B", "R", "", "", "N"])
        self.assertIn("BOUGHT 101 RCA AT 99.", out)
        self.assertIn("RADIO CORPORATION IS GOING UP", out)
        self.assertIn("OWED 8,999 DOLLARS. B, S OR H", out)
        self.assertIn("MARGIN CALL. YOUR SHARES ARE SOLD", out)
        self.assertIn("- MARGIN CALL -", out)
        self.assertIn("OCTOBER 24, 1929", out)
        self.assertNotIn("THU OCT 24 CLOSE", out)
        self.assertEqual(out.count("TEAR HERE"), 2)

    def test_a_fortune(self):
        out = self.play(["Y", "B", "R", "", "S", "", "", "N"])  # 99 to 105 on margin
        self.assertIn("- A FORTUNE -", out)
        noon = out.split("THU OCT 24 NOON")[1].split("THU OCT 24 CLOSE")[0]
        self.assertNotIn("S OR H:", noon)                        # nothing to do at noon
        self.assertNotIn("S OR H:", out.split("TUE OCT 29")[1])  # nor on Black Tuesday

    def test_sell_orders_only_at_noon_and_the_bankers_save_the_day(self):
        out = self.play(["N", "B", "G", "", "", "B", "H", "S", "", "N"])
        noon = out.split("THU OCT 24 NOON")[1].split("THU OCT 24 CLOSE")[0]
        self.assertIn("SELL NOW, OR WAIT", noon)
        self.assertIn("S OR H: ", noon)
        self.assertIn("SELL ORDERS ONLY", noon)
        self.assertIn("SOLD FOR 1,020 DOLLARS", out)            # 15 GM at the close
        self.assertIn("- OUT IN TIME -", out)

    def test_holding_through_without_margin(self):
        out = self.play(["N", "B", "G", "", "", "", "", "", "H", "N"])
        self.assertIn("S OR H: ", out.split("TUE OCT 29")[1])
        self.assertIn("- STILL HOLDING -", out)

    def test_no_buying_on_crash_day_and_bad_keys(self):
        out = self.play(["N", "Q", "B", "Z", "B", "X", "", "", "", "", "", "B", "S", "N"])
        self.assertIn("B, S OR H, PLEASE.", out)
        self.assertIn("G, R OR X, PLEASE.", out)
        self.assertIn("NO ONE IS BUYING TODAY", out)
        self.assertIn("- A LOSS -", out)

    def test_walked_away(self):
        self.assertIn("GAME OVER", self.play(["N"]))
