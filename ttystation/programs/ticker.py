"""The 1929 Stock Market: five days on the ticker, then the crash.

The visitor starts with 1,000 dollars in October 1929. Each trading day the
machine types one line of ticker tape and a line of news, and the visitor
buys (B), sells everything (S) or holds (H, or CAR RET). The broker offers
margin at the start, as brokers did: put down 10 percent, borrow the rest.

    MON OCT 21   GM 66 UP 2   RCA 99 UP 5   X 232 UP 4

Prices climb for four days. On the fifth, Black Tuesday, they fall, and a
visitor who bought on margin gets a margin call. The ending prints a
statement of account between tear lines, with what happened next.

The companies are three that led the 1929 market: General Motors (GM),
Radio Corporation of America (RCA) and U.S. Steel (X on the tape). The
prices are simplified for the game; their shapes, and the 1932 lows, follow
the real ones.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from ..terminal import Teletype
from .base import Program
from .games import IDLE_MESSAGE, play_again

START = 1000
MARGIN = 10   # buying on margin: one dollar down buys this many dollars of stock

# Symbol, name, closing prices (Friday before, then the five trading days), the 1932 low.
STOCKS = (
    ("GM", "GENERAL MOTORS", (64, 66, 69, 72, 66, 44), 8),
    ("RCA", "RADIO CORPORATION", (94, 99, 105, 112, 101, 58), 3),
    ("X", "U.S. STEEL", (228, 232, 239, 247, 236, 186), 22),
)
DAYS = ("MON OCT 21", "TUE OCT 22", "WED OCT 23", "THU OCT 24", "TUE OCT 29")
NEWS = (
    "LOANS TO BROKERS AT A NEW RECORD. EVERYONE IS BUYING.",
    "A SHOESHINE BOY ON WALL STREET GIVES STOCK TIPS.",
    "AN ECONOMIST SAYS STOCKS ARE AT 'A PERMANENTLY HIGH PLATEAU.'",
    "BLACK THURSDAY: PANIC AT NOON. BANKERS BUY, AND THE MARKET STEADIES.",
    "BLACK TUESDAY: 16 MILLION SHARES SOLD. THE TAPE RUNS HOURS LATE.",
)
KEYS = {"G": "GM", "R": "RCA", "X": "X"}


def prices_for_game(rng: random.Random) -> dict[str, list[int]]:
    """Each game's prices: the shape of the real week, a little different each time."""
    out = {}
    for symbol, _, closes, _ in STOCKS:
        path = [closes[0]]
        for base in closes[1:]:
            path.append(max(1, round(base * (1 + rng.uniform(-0.02, 0.02)))))
        out[symbol] = path
    return out


def money(amount: float) -> str:
    """'1,250 DOLLARS', '- 3,400 DOLLARS' (owed)."""
    whole = round(amount)
    return f"{'- ' if whole < 0 else ''}{abs(whole):,} DOLLARS"


@dataclass
class Account:
    cash: float = START
    loan: float = 0
    shares: dict[str, int] = field(default_factory=dict)
    margin: bool = False

    def value(self, prices: dict[str, int]) -> float:
        return sum(n * prices[s] for s, n in self.shares.items())

    def worth(self, prices: dict[str, int]) -> float:
        return self.cash + self.value(prices) - self.loan

    def buy(self, symbol: str, price: int) -> int:
        """As many shares as the cash buys (ten times as many on margin). The number bought."""
        power = self.cash * (MARGIN if self.margin else 1)
        count = int(power // price)
        if count < 1:
            return 0
        cost = count * price
        down = cost / MARGIN if self.margin else cost
        self.cash -= down
        self.loan += cost - down
        self.shares[symbol] = self.shares.get(symbol, 0) + count
        return count

    def sell_all(self, prices: dict[str, int]) -> float:
        """Sell everything and pay back the loan. What the sale brought."""
        proceeds = self.value(prices)
        self.cash += proceeds - self.loan
        self.loan = 0
        self.shares = {}
        return proceeds


def tape(day: int, prices: dict[str, list[int]]) -> str:
    """'MON OCT 21   GM 66 UP 2   RCA 99 UP 5   X 232 UP 4'"""
    parts = [DAYS[day - 1]]
    for symbol, *_ in STOCKS:
        now, before = prices[symbol][day], prices[symbol][day - 1]
        change = now - before
        move = f"UP {change}" if change > 0 else f"DN {-change}" if change < 0 else "UNCH"
        parts.append(f"{symbol} {now} {move}")
    return "   ".join(parts)


def ending(account: Account, today: dict[str, int], margin_called: bool) -> tuple[str, list[str]]:
    """The outcome, and what happened next, for the statement."""
    worth = account.worth(today)
    if margin_called:
        if worth < 0:
            return "MARGIN CALL", [f"THE BROKER SOLD YOU OUT, AND YOU STILL OWE {money(-worth)}.",
                                   "IN 1929 MANY PEOPLE OWED MORE THAN THEY EVER HAD."]
        return "MARGIN CALL", ["THE BROKER SOLD YOUR SHARES TO PAY BACK THE LOAN.",
                               f"WHAT WAS LEFT: {money(worth)}."]
    if account.shares:
        low = {symbol: low for symbol, _, _, low in STOCKS}
        later = sum(n * low[s] for s, n in account.shares.items()) + account.cash
        return "STILL HOLDING", [f"YOU KEPT YOUR SHARES. BY 1932 THEY WERE WORTH {money(later)},",
                                 "AND THE MARKET TOOK 25 YEARS TO CLIMB BACK."]
    if round(worth) > START * 1.5:
        return "A FORTUNE", ["YOU SOLD AT THE TOP AND GOT OUT IN TIME.",
                             "FEW DID: MOST WAITED FOR PRICES TO COME BACK."]
    if round(worth) > START:
        return "OUT IN TIME", ["YOU SOLD BEFORE THE CRASH AND KEPT A PROFIT.",
                               "THE CAREFUL ONES SLEPT WELL THAT WEEK."]
    if round(worth) == START and not account.shares:
        return "SAFE IN THE MATTRESS", ["YOU NEVER BOUGHT A SHARE. NEXT, THOUGH, CAME THE BANK",
                                        "FAILURES, SO A MATTRESS WAS NOT A BAD PLACE FOR IT."]
    return "A LOSS", ["YOU SOLD FOR LESS THAN YOU PAID. IT COULD HAVE BEEN MUCH WORSE."]


def statement(title: str, worth: float, notes: list[str], width: int) -> list[str]:
    """The statement of account, boxed in characters every Teletype prints."""
    inner = min(width, 60) - 4
    rows = ["STATION BROKERAGE CO.   STATEMENT OF ACCOUNT", "OCTOBER 29, 1929", "",
            f"STARTED WITH  {money(START)}", f"ENDED WITH  {money(worth)}", "",
            f"- {title} -"]
    pad = " " * max(0, (width - inner - 4) // 2)
    box = [pad + "." + "-" * (inner + 2) + "."]
    box += [pad + ": " + row[:inner].center(inner) + " :" for row in rows]
    box.append(pad + "'" + "-" * (inner + 2) + "'")
    return box + [""] + notes


class TickerProgram(Program):
    key = "S"
    title = "THE 1929 STOCK MARKET"

    def run(self, tty: Teletype) -> None:
        while True:
            if not self.play_one(tty):
                return
            if not play_again(tty, self.settings.get("idle_timeout", 300)):
                return

    def ask(self, tty: Teletype, prompt: str) -> str | None:
        answer = tty.read_line(prompt, timeout=self.settings.get("idle_timeout", 300))
        return None if answer is None else answer.strip().upper()

    def play_one(self, tty: Teletype) -> bool:
        """One game. False if the visitor walked away."""
        rng = random.Random()
        prices = prices_for_game(rng)
        account = Account()
        tty.newline()
        tty.paragraph(f"OCTOBER 1929. YOU HAVE {money(START)} AND FIVE DAYS ON THE STOCK "
                      "MARKET. THE TAPE: GM GENERAL MOTORS, RCA RADIO CORPORATION, X U.S. STEEL. "
                      "EACH DAY: B TO BUY, S TO SELL EVERYTHING, H OR CAR RET TO HOLD.")
        answer = self.ask(tty, "YOUR BROKER OFFERS MARGIN: PUT DOWN 10 PERCENT, BORROW THE REST. "
                               "Y OR N: ")
        if answer is None:
            tty.line(IDLE_MESSAGE)
            return False
        account.margin = answer.startswith("Y")
        if account.margin:
            tty.line(f"ON MARGIN. YOUR {money(START)} BUYS UP TO {money(START * MARGIN)} OF STOCK.")
        margin_called = False
        for day in range(1, 6):
            today = {s: prices[s][day] for s in prices}
            tty.newline()
            tty.paragraph(tape(day, prices))  # one line, or wrapped on narrow paper
            tty.paragraph(NEWS[day - 1])
            if day == 5 and account.loan:
                margin_called = True
                tty.paragraph("A TELEGRAM FROM YOUR BROKER: MARGIN CALL. YOUR SHARES ARE SOLD AT "
                              "TODAY'S PRICES TO PAY THE LOAN.")
                account.sell_all(today)
                break
            if day == 5 and not account.shares:
                break  # nothing to sell, and no one is buying
            if not self.trade(tty, account, today, last=day == 5):
                return False
        final = {s: prices[s][5] for s in prices}
        title, notes = ending(account, final, margin_called)
        worth = account.worth(final)
        tty.newline()
        tty.tear_top()
        for line in statement(title, worth, notes, tty.width):
            tty.line(line.rstrip())
        tty.tear(self.settings.get("feed_lines", 6))
        if title in ("A FORTUNE", "OUT IN TIME"):
            tty.ring("win")
        return True

    def trade(self, tty: Teletype, account: Account, today: dict[str, int], last: bool) -> bool:
        """One day's choice. False if the visitor walked away."""
        while True:
            held = ", ".join(f"{n} {s}" for s, n in account.shares.items()) or "NO SHARES"
            owed = f" OWED {money(account.loan)}." if account.loan else ""
            choices = "S OR H" if last else "B, S OR H"
            prompt = f"{held}. CASH {money(account.cash)}.{owed} {choices}: "
            answer = self.ask(tty, prompt)
            if answer is None:
                tty.line(IDLE_MESSAGE)
                return False
            if answer in ("", "H"):
                return True
            if answer.startswith("S"):
                if not account.shares:
                    tty.line("NOTHING TO SELL.")
                    continue
                proceeds = account.sell_all(today)
                tty.line(f"SOLD FOR {money(proceeds)}. CASH NOW {money(account.cash)}.")
                return True
            if answer.startswith("B"):
                if last:
                    tty.line("NO ONE IS BUYING TODAY. S OR H.")
                    continue
                which = self.ask(tty, "BUY WHICH? G GM, R RCA, X STEEL: ")
                if which is None:
                    tty.line(IDLE_MESSAGE)
                    return False
                symbol = KEYS.get(which[:1])
                if symbol is None:
                    tty.line("G, R OR X, PLEASE.")
                    continue
                count = account.buy(symbol, today[symbol])
                if not count:
                    tty.line(f"NOT ENOUGH CASH FOR ONE SHARE OF {symbol}.")
                    continue
                tty.line(f"BOUGHT {count} {symbol} AT {today[symbol]}.")
                return True
            tty.line("B, S OR H, PLEASE.")
