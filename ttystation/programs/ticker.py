"""The 1929 Stock Market: a week on the ticker, then the crash.

The visitor starts with 1,000 dollars in October 1929. Each trading session
the machine types one line of ticker tape and a line of news, and the
visitor buys (B), sells everything (S) or holds (H, or CAR RET). The broker
offers margin at the start, as brokers did: put down 10 percent, borrow the
rest.

    MON OCT 21   GM 66 UP 2   RCA 99 UP 5   X 232 UP 4

The week, and what can go wrong in it:

- Monday to Wednesday the market climbs, mostly. Each game one tip comes
  along (from a barber, a shoeshine boy...) that may be right or wrong, and
  in some games Wednesday ends in a sell-off.
- Black Thursday comes twice: at noon, in the middle of the panic, and at
  the close, after the bankers bought and the market steadied. At noon the
  telephones are jammed and there is only selling; the visitor does not
  know the bankers are coming.
- Black Monday (Oct. 28) and Black Tuesday (Oct. 29): the crash.

The broker checks every account on margin after every session, as brokers
did: when what the visitor owns falls under 5 percent of the stock's value,
that is a margin call, the shares are sold, and the game is over. On Black
Tuesday every margin account is called.

The ending prints a statement of account between tear lines, with what
happened next.

The companies are three that led the 1929 market: General Motors (GM),
Radio Corporation of America (RCA) and U.S. Steel (X on the tape). The
prices are simplified for the game; the 1932 lows follow the real ones.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from ..terminal import Teletype
from .base import Program
from .games import IDLE_MESSAGE, play_again

START = 1000
MARGIN = 10          # buying on margin: one dollar down buys this many dollars of stock
MAINTENANCE = 0.05   # the broker calls when what you own is under this share of the stock's value

# Symbol, name, Friday's close (Oct. 18), how hard it swings, the 1932 low.
STOCKS = (
    ("GM", "GENERAL MOTORS", 64, 1.0, 8),
    ("RCA", "RADIO CORPORATION", 94, 1.5, 3),
    ("X", "U.S. STEEL", 228, 0.8, 22),
)
# The sessions: (the tape's label, the date for the statement)
SESSIONS = (
    ("MON OCT 21", "OCTOBER 21, 1929"),
    ("TUE OCT 22", "OCTOBER 22, 1929"),
    ("WED OCT 23", "OCTOBER 23, 1929"),
    ("THU OCT 24 NOON", "OCTOBER 24, 1929"),
    ("THU OCT 24 CLOSE", "OCTOBER 24, 1929"),
    ("MON OCT 28", "OCTOBER 28, 1929"),
    ("TUE OCT 29", "OCTOBER 29, 1929"),
)
NOON, LAST = 4, len(SESSIONS)
# How far the market moves each session (times each stock's swing), and the news.
MOVES = (0.02, 0.025, 0.03, -0.15, 0.14, -0.13, -0.13)
JITTER = 0.04       # how far a session may stray from that, either way
SELL_OFF = -0.06     # Wednesday, in the games where it ends in a sell-off
NEWS = (
    "LOANS TO BROKERS AT A NEW RECORD. EVERYONE IS BUYING.",
    "A SHOESHINE BOY ON WALL STREET GIVES STOCK TIPS.",
    "AN ECONOMIST SAYS STOCKS ARE AT 'A PERMANENTLY HIGH PLATEAU.'",
    "BLACK THURSDAY: PANIC ON THE FLOOR, AND THE TAPE RUNS AN HOUR LATE. THE BIG "
    "BANKERS ARE MEETING ACROSS THE STREET. SELL NOW, OR WAIT FOR THE CLOSE?",
    "THE BANKERS BOUGHT, AND THE MARKET STEADIED. 'THE WORST IS OVER,' SAY THE PAPERS.",
    "BLACK MONDAY: NO BANKERS THIS TIME. SELLING ALL DAY.",
    "BLACK TUESDAY: 16 MILLION SHARES SOLD. THE TAPE RUNS HOURS LATE.",
)
SELL_OFF_NEWS = "A SELL-OFF IN THE LAST HOUR. BROKERS SAY IT IS NOTHING TO WORRY ABOUT."
TIP_SOURCES = ("YOUR BARBER", "A SHOESHINE BOY", "A MAN ON THE TRAIN", "YOUR BROTHER-IN-LAW",
               "THE ELEVATOR OPERATOR", "A FELLOW AT THE CLUB")
TIP = 0.07           # how far a tip moves its stock the next session, up or down
KEYS = {"G": "GM", "R": "RCA", "X": "X"}


@dataclass
class Market:
    """One game's week: prices[symbol][session] (0 is Friday's close), news
    for each session, and tips by session."""
    prices: dict[str, list[int]]
    news: list[str]
    tips: dict[int, str] = field(default_factory=dict)

    def at(self, session: int) -> dict[str, int]:
        return {s: path[session] for s, path in self.prices.items()}


def prices_for_game(rng: random.Random) -> Market:
    """Each game's week: the shape of the real one, different each time."""
    moves = list(MOVES)
    news = list(NEWS)
    if rng.random() < 0.5:
        moves[2] = SELL_OFF
        news[2] = SELL_OFF_NEWS
    tip_session = rng.choice((1, 2))
    tipped = rng.choice(STOCKS)
    tip_up = rng.random() < 0.5
    tips = {tip_session: f"A TIP FROM {rng.choice(TIP_SOURCES)}: {tipped[1]} IS GOING UP."}
    prices = {}
    for symbol, _, friday, swing, _ in STOCKS:
        path = [friday]
        for session, move in enumerate(moves, 1):
            jitter = JITTER if session <= 3 else 0.02
            change = (move + rng.uniform(-jitter, jitter)) * swing
            if symbol == tipped[0] and session == tip_session + 1:
                change += (TIP if tip_up else -TIP) * swing
            path.append(max(1, round(path[-1] * (1 + change))))
        prices[symbol] = path
    return Market(prices, news, tips)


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
    bought: bool = False

    def value(self, prices: dict[str, int]) -> float:
        return sum(n * prices[s] for s, n in self.shares.items())

    def worth(self, prices: dict[str, int]) -> float:
        return self.cash + self.value(prices) - self.loan

    def called(self, prices: dict[str, int]) -> bool:
        """Whether the broker makes a margin call at these prices."""
        if not self.loan:
            return False
        value = self.value(prices)
        return value - self.loan < MAINTENANCE * value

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
        self.bought = True
        return count

    def sell_all(self, prices: dict[str, int]) -> float:
        """Sell everything and pay back the loan. What the sale brought."""
        proceeds = self.value(prices)
        self.cash += proceeds - self.loan
        self.loan = 0
        self.shares = {}
        return proceeds


def tape(session: int, prices: dict[str, list[int]]) -> str:
    """'MON OCT 21   GM 66 UP 2   RCA 99 UP 5   X 232 UP 4'"""
    parts = [SESSIONS[session - 1][0]]
    for symbol, *_ in STOCKS:
        now, before = prices[symbol][session], prices[symbol][session - 1]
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
        low = {symbol: low for symbol, *_, low in STOCKS}
        later = sum(n * low[s] for s, n in account.shares.items()) + account.cash
        return "STILL HOLDING", [f"YOU KEPT YOUR SHARES. BY 1932 THEY WERE WORTH {money(later)},",
                                 "AND THE MARKET TOOK 25 YEARS TO CLIMB BACK."]
    if round(worth) > START * 1.5:
        return "A FORTUNE", ["YOU SOLD NEAR THE TOP AND GOT OUT IN TIME.",
                             "FEW DID: MOST WAITED FOR PRICES TO COME BACK."]
    if round(worth) > START:
        return "OUT IN TIME", ["YOU SOLD BEFORE THE CRASH AND KEPT A PROFIT.",
                               "THE CAREFUL ONES SLEPT WELL THAT WEEK."]
    if round(worth) == START and not account.bought:
        return "SAFE IN THE MATTRESS", ["YOU NEVER BOUGHT A SHARE. NEXT, THOUGH, CAME THE BANK",
                                        "FAILURES, SO A MATTRESS WAS NOT A BAD PLACE FOR IT."]
    if round(worth) == START:
        return "BROKE EVEN", ["YOU CAME OUT WHERE YOU WENT IN. THAT WEEK, IT WAS A WIN."]
    return "A LOSS", ["YOU SOLD FOR LESS THAN YOU PAID. IT COULD HAVE BEEN MUCH WORSE."]


def statement(title: str, worth: float, notes: list[str], width: int,
              date: str = SESSIONS[-1][1]) -> list[str]:
    """The statement of account, boxed in characters every Teletype prints."""
    inner = min(width, 60) - 4
    rows = ["STATION BROKERAGE CO.   STATEMENT OF ACCOUNT", date, "",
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
        market = prices_for_game(random.Random())
        account = Account()
        tty.newline()
        tty.paragraph(f"OCTOBER 1929. YOU HAVE {money(START)} AND A WEEK ON THE STOCK MARKET. "
                      "THE TAPE: GM GENERAL MOTORS, RCA RADIO CORPORATION, X U.S. STEEL. "
                      "EACH TIME: B TO BUY, S TO SELL EVERYTHING, H OR CAR RET TO HOLD.")
        answer = self.ask(tty, "YOUR BROKER OFFERS MARGIN: PUT DOWN 10 PERCENT, BORROW THE REST. "
                               "Y OR N: ")
        if answer is None:
            tty.line(IDLE_MESSAGE)
            return False
        account.margin = answer.startswith("Y")
        if account.margin:
            tty.paragraph(f"ON MARGIN. YOUR {money(START)} BUYS UP TO {money(START * MARGIN)} OF "
                          "STOCK. IF PRICES FALL TOO FAR, THE BROKER SELLS YOU OUT.")
        margin_called = False
        session = 1
        for session in range(1, LAST + 1):
            today = market.at(session)
            tty.newline()
            tty.paragraph(tape(session, market.prices))  # one line, or wrapped on narrow paper
            tty.paragraph(market.news[session - 1])
            if session in market.tips:
                tty.paragraph(market.tips[session])
            if account.called(today) or (session == LAST and account.loan):
                margin_called = True
                tty.paragraph("A TELEGRAM FROM YOUR BROKER: MARGIN CALL. YOUR SHARES ARE SOLD AT "
                              "TODAY'S PRICES TO PAY THE LOAN.")
                account.sell_all(today)
                break
            if session == LAST and not account.shares:
                break  # nothing to sell, and no one is buying
            if session == NOON and not account.shares:
                continue  # sell orders only, and nothing to sell
            if not self.trade(tty, account, today, session):
                return False
        final = market.at(session)
        title, notes = ending(account, final, margin_called)
        worth = account.worth(final)
        tty.newline()
        tty.tear_top()
        for line in statement(title, worth, notes, tty.width, SESSIONS[session - 1][1]):
            tty.line(line.rstrip())
        tty.tear(self.settings.get("feed_lines", 6))
        if title in ("A FORTUNE", "OUT IN TIME"):
            tty.ring("win")
        return True

    def trade(self, tty: Teletype, account: Account, today: dict[str, int], session: int) -> bool:
        """One session's choice. False if the visitor walked away. At Thursday
        noon and on Black Tuesday there is only selling."""
        no_buying = {NOON: "THE TELEPHONES ARE JAMMED: SELL ORDERS ONLY. S OR H.",
                     LAST: "NO ONE IS BUYING TODAY. S OR H."}.get(session)
        while True:
            held = ", ".join(f"{n} {s}" for s, n in account.shares.items()) or "NO SHARES"
            owed = f" OWED {money(account.loan)}." if account.loan else ""
            choices = "S OR H" if no_buying else "B, S OR H"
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
                if no_buying:
                    tty.line(no_buying)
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
