"""THE 1929 STOCK MARKET: five days on the ticker, then the crash."""

import copy
import random
import unittest
from functools import partial

from ttystation.baudot import BaudotCodec
from ttystation.config import DEFAULTS
from ttystation.programs import ticker
from ttystation.programs.ticker import (STOCKS, Account, TickerProgram, ending, money,
                                        prices_for_game, statement, tape)
from ttystation.terminal import Teletype

from .test_core import KeyboardLink

FIXED = {symbol: list(closes) for symbol, _, closes, _ in STOCKS}


class MarketTests(unittest.TestCase):
    def test_prices_keep_the_shape_of_the_week(self):
        for seed in range(50):
            prices = prices_for_game(random.Random(seed))
            for symbol, path in prices.items():
                self.assertLess(path[1], path[3], symbol)          # climbing
                self.assertLess(path[4], path[3], symbol)          # Black Thursday dips
                self.assertLess(path[5], path[4] * 0.85, symbol)   # the crash

    def test_tape(self):
        self.assertEqual(tape(1, FIXED), "MON OCT 21   GM 66 UP 2   RCA 99 UP 5   X 232 UP 4")
        self.assertIn("RCA 58 DN 43", tape(5, FIXED))

    def test_buying_on_margin_and_selling(self):
        account = Account(margin=True)
        self.assertEqual(account.buy("RCA", 100), 100)
        self.assertEqual((account.cash, account.loan), (0, 9000))
        self.assertEqual(account.worth({"RCA": 110, "GM": 0, "X": 0}), 2000)
        account.sell_all({"RCA": 110, "GM": 0, "X": 0})
        self.assertEqual((account.cash, account.loan, account.shares), (2000, 0, {}))
        self.assertEqual(Account().buy("X", 2000), 0)

    def test_endings(self):
        crash = {s: FIXED[s][5] for s in FIXED}
        owe = Account(margin=True)
        owe.buy("RCA", 100)
        owe.sell_all(crash)
        self.assertEqual(ending(owe, crash, True)[0], "MARGIN CALL")
        self.assertIn("STILL OWE", ending(owe, crash, True)[1][0])
        self.assertEqual(ending(Account(cash=2600), crash, False)[0], "A FORTUNE")
        self.assertEqual(ending(Account(cash=1100), crash, False)[0], "OUT IN TIME")
        self.assertEqual(ending(Account(), crash, False)[0], "SAFE IN THE MATTRESS")
        holder = Account()
        holder.buy("RCA", 100)
        title, notes = ending(holder, crash, False)
        self.assertEqual(title, "STILL HOLDING")
        self.assertIn("BY 1932", notes[0])

    def test_statement_fits_and_prints(self):
        for width in (40, 72):
            lines = statement("MARGIN CALL", -3080, ["A NOTE."], width)
            self.assertLessEqual(max(len(line) for line in lines), width)
            text = "\n".join(lines)
            self.assertIn(money(-3080), text)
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

    def test_margin_call(self):
        out = self.play(["Y", "B", "R", "", "", "", "N"])
        self.assertIn("BOUGHT 101 RCA AT 99.", out)
        self.assertIn("OWED 8,999 DOLLARS. B, S OR H", out)
        self.assertIn("MARGIN CALL. YOUR SHARES ARE SOLD", out)
        self.assertIn("- MARGIN CALL -", out)
        self.assertEqual(out.count("TEAR HERE"), 2)

    def test_a_fortune(self):
        out = self.play(["Y", "B", "R", "", "S", "", "N"])  # bought at 99, sold at 112 on margin
        self.assertIn("- A FORTUNE -", out)
        self.assertNotIn("S OR H:", out.split("TUE OCT 29")[1])  # nothing to do on crash day

    def test_holding_through_without_margin(self):
        out = self.play(["N", "B", "G", "", "", "", "H", "N"])
        self.assertIn("S OR H: ", out.split("TUE OCT 29")[1])
        self.assertIn("- STILL HOLDING -", out)

    def test_no_buying_on_crash_day_and_bad_keys(self):
        out = self.play(["N", "Q", "B", "Z", "B", "X", "", "", "", "B", "S", "N"])
        self.assertIn("B, S OR H, PLEASE.", out)
        self.assertIn("G, R OR X, PLEASE.", out)
        self.assertIn("NO ONE IS BUYING TODAY", out)
        self.assertIn("- A LOSS -", out)

    def test_walked_away(self):
        self.assertIn("GAME OVER", self.play(["N"]))
