"""Wolfpack: escort a convoy through a pack of hidden U-boats.

The visitor commands an escort guarding three ships of a wartime convoy.
U-boats lie hidden on an 8 by 8 grid, columns A to H and rows 1 to 8, one
three squares long and the others two; they never touch, not even corner to
corner. Each turn the visitor fires at a square:

    FIRE AT: D4
    D4 MISS. ASDIC CONTACT.
    PERISCOPE SIGHTED, ROW 5.
    FIRE AT: C5
    C5 HIT. U-BOAT DAMAGED.

ASDIC CONTACT means a U-boat is in a square next to the shot (corners
count); in a gale, heavy seas make ASDIC miss some contacts, so a plain
MISS proves less. Each U-boat has a hidden clock: when it runs out it
torpedoes a ship, then dives and slips away to a new hiding place, so what
was learned about it is lost. One turn before, a lookout sights its
periscope (the bell rings once). A hit puts a U-boat off its attack. When
a ship goes down with men in the water, the visitor chooses: stop for
survivors, saving most of them at the cost of a turn, or steam on, and the
record says no attempt was made to pick them up.

A session is a run of convoys in one stretch of the war. The escort sails
each one home from where the last arrived, as escort groups did: west with
an ON or ONS convoy from Liverpool, back east with an HX or SC, now and then
north to Russia with a PQ or JW convoy and back with a QP or RA, or an AT
troop convoy from New York, as the date allows. The convoy's speed sets the turns: a slow convoy is longer under
attack. The ships are steam merchants, tankers, Liberty and Victory ships
and troopships, each type in the years it sailed, with cargo for the route.
A ship that is sunk is not seen again in the session; one that arrives may
sail again from where it arrived. Each convoy is harder than the last, and
one that loses all three ships ends the session.

After each game a line gives the session's losses so far; when the
visitor stops playing, the record prints once, between tear lines to take
home: a signal to the Admiralty for each convoy, then the ships lost the
way the official loss lists wrote them (the date, the ship, the convoy, how
and where, the dead and survivors), then the U-boats sunk, a line each.
U-boats are recorded by type, not by number: every number was a real boat,
and a game should not invent the fate of a real crew.

Ship names are made up. Convoy numbers follow the real series for the date,
approximately.

Keys forgiven: Q W E R T Y U I are the figures 1 to 8 on a Teletype
keyboard, so BR is read as B4; a keyboard left in FIGS sends ?4, read as B4
too; row first (4B) works. M (or ?) prints the shots so far.

The game itself (Game) prints nothing: fire() returns events, and the
program words them, so it can be played and tested without a Teletype.
"""

from __future__ import annotations

import random
from collections import deque
from dataclasses import dataclass, field
from datetime import date, timedelta

from ..baudot import table_for
from ..terminal import Teletype
from .base import Program
from .games import IDLE_MESSAGE

SIZE = 8
COLUMNS = "ABCDEFGH"
LENGTHS = (3, 2, 2)      # the U-boats' lengths, the first n of them
# The clocks, in turns: first attacks (one per U-boat), after an attack, and
# how far a hit puts a U-boat off. Tuned with tests/test_wolfpack.py's bots.
START_CLOCKS = (12, 15, 18)
RELOAD = 9
HIT_DELAY = 4
# Each convoy in a session is harder than the last: the clocks run a turn
# shorter every second convoy, four at most, and from the seventh convoy
# one more U-boat waits (three at most). A careful player loses a whole
# convoy, which ends the session, after about eight.
FASTER = 0.5             # turns off the clocks, per convoy before this one
FASTEST = 4
MORE_FROM = 6            # convoys before this one, for the extra U-boat
GALE_HEARING = 0.5       # in a gale, the share of contacts ASDIC still reports

# ── The war ─────────────────────────────────────────────────────────────────

FIRST_SAILING = date(1941, 8, 1)
LAST_START = date(1944, 12, 1)
VE_DAY = date(1945, 5, 8)
NEW_YORK_FROM = date(1942, 9, 15)   # HX and SC sailed from New York, ON to it, from here


@dataclass(frozen=True)
class Route:
    series: str
    eastbound: bool         # towards Britain or Russia, loaded; westbound: often in ballast
    start: str              # where the escort must be to sail with it: AMERICA, BRITAIN or RUSSIA
    end: str
    knots: int
    turns: int              # shots until port
    days: int               # the crossing
    first: date             # the series' first and last sailing, and their numbers,
    first_number: int       # for a convoy number that fits the date
    last: date
    last_number: int
    arctic: bool = False
    troops: bool = False


A, B, R = "AMERICA", "BRITAIN", "RUSSIA"
ROUTES = (
    Route("HX", True, A, B, 9, 20, 14, date(1939, 9, 16), 1, date(1945, 5, 23), 358),
    Route("SC", True, A, B, 7, 23, 17, date(1940, 8, 15), 1, date(1945, 5, 25), 177),
    Route("ON", False, B, A, 9, 20, 14, date(1941, 7, 26), 1, date(1945, 5, 27), 305),
    Route("ONS", False, B, A, 7, 23, 17, date(1943, 3, 15), 1, date(1945, 5, 26), 51),
    Route("PQ", True, B, R, 8, 22, 10, date(1941, 9, 28), 1, date(1942, 9, 2), 18, arctic=True),
    Route("QP", False, R, B, 8, 22, 10, date(1941, 9, 28), 1, date(1942, 11, 17), 15, arctic=True),
    Route("JW", True, B, R, 8, 22, 10, date(1942, 12, 15), 51, date(1945, 4, 16), 66, arctic=True),
    Route("RA", False, R, B, 8, 22, 10, date(1942, 12, 30), 51, date(1945, 5, 23), 67, arctic=True),
    Route("AT", True, A, B, 14, 16, 10, date(1942, 3, 1), 1, date(1945, 5, 1), 100, troops=True),
)
RARE = 0.08              # how often an Arctic or troop convoy sails, when one can

TYPES = {
    "merchant": "STEAM MERCHANT",
    "tanker": "MOTOR TANKER",
    "liberty": "LIBERTY SHIP",
    "victory": "VICTORY SHIP",
    "troopship": "TROOPSHIP",
}
SINCE = {"liberty": date(1942, 3, 1), "victory": date(1944, 6, 1)}
NAMES = {
    "merchant": ("ARDMORE", "BELLHAVEN", "CORVUS", "GLENROSS", "KITTIWAKE", "MARLOW STAR",
                 "PENRITH", "SILVERDALE", "TREVOSE BAY", "DUNMORE", "LOCH AWE", "NORTHGATE",
                 "CRAIGMILL", "HOLMBURY HEAD", "RAVENSCAR", "STRATHGOWAN", "WESTWOOD PARK",
                 "FENWICK GRANGE", "ALDERNEY ROSE", "BRAEMOOR", "CALDERDALE", "MOSSFORD",
                 "TORRIDON BAY", "WHITBY ABBEY"),
    "tanker": ("SILVER FERN", "CASPIAN STAR", "ORLANDO BAY", "MARIGOLD", "THAMES PEARL",
               "NORTH LIGHT", "CORDOVA", "AMBER WAVE", "HELVELLYN", "BRIGHTSTONE",
               "SOLWAY FIRTH", "ARCADY"),
    "liberty": ("SILAS WHITCOMB", "EZRA T. CALDWELL", "MARTHA BRANDON", "JOSIAH PENROSE",
                "HIRAM ASHBY", "CLARA MAYFIELD", "ELIAS VANDERMEER", "THADDEUS COLBY",
                "OBADIAH FENN", "LUCINDA HALE", "AMOS W. KEMP", "JEDEDIAH STROUD",
                "HORACE PELLINGTON", "ABIGAIL ROWE", "CORNELIUS DRAKE", "WINSLOW TABOR"),
    "victory": ("MILLHAVEN VICTORY", "CEDAR BLUFF VICTORY", "PINE HOLLOW VICTORY",
                "ASHGROVE VICTORY", "LAKEMONT VICTORY", "STONEBRIDGE VICTORY",
                "ELM RIDGE VICTORY", "FAIRCREST VICTORY", "GLENWOOD VICTORY", "OAKMERE VICTORY"),
    "troopship": ("AVALON STAR", "LADY GLENCAIRN", "CORONA BAY", "ARCADIAN", "SOVEREIGN BELLE",
                  "NORTHERN EMPRESS", "CAPE ORMOND", "QUEEN OF THE WEST"),
}
# Made-up names when a long session has used every one: Empire ships were
# the British government's own, all named EMPIRE something.
SPARE = ("ARROW", "BEACON", "CHAMPION", "DAWN", "EAGLE", "FALCON", "GUARDIAN", "HARVEST",
         "ISLAND", "JUSTICE", "KESTREL", "LANCER", "MEADOW", "NORSEMAN", "OUTPOST", "PILGRIM")
CARGO = {
    "east": ("WHEAT", "STEEL", "BEEF", "TIMBER", "SUGAR", "TRUCKS", "AIRCRAFT PARTS", "COPPER",
             "FLOUR", "TINNED MILK", "MACHINE TOOLS", "AMMUNITION", "BACON", "CHEESE", "COTTON"),
    "oil": ("FUEL OIL", "AVIATION SPIRIT", "PETROL"),
    "west": ("IN BALLAST", "IN BALLAST", "IN BALLAST", "COAL", "WHISKY", "CHINA CLAY",
             "MAIL AND GENERAL CARGO", "MACHINERY"),
    "russia": ("TANKS", "FIGHTER AIRCRAFT", "TRUCKS", "AMMUNITION", "ALUMINUM", "RAILWAY ENGINES"),
    "from russia": ("IN BALLAST", "IN BALLAST", "TIMBER"),
}
BALLAST = "IN BALLAST"


def month_day(day: date, pad: bool = False) -> str:
    """'OCT 14 1942'; padded, 'MAR  8 1944', so a column of them lines up."""
    return f"{day:%b} {day.day:>{2 if pad else 1}} {day.year}".upper()


def convoy_number(route: Route, day: date) -> int:
    span = (route.last - route.first).days
    share = min(1.0, max(0.0, (day - route.first).days / span))
    return route.first_number + round(share * (route.last_number - route.first_number))


def routes_for(day: date, start: str = "") -> tuple[list[Route], list[Route]]:
    """The routes sailing on a day from where the escort is (anywhere, at
    first): the usual ones, and the rare. From Russia the only way home is
    the Arctic, so there those are the usual ones."""
    sailing = [r for r in ROUTES if r.first <= day <= r.last]
    if start:
        here = [r for r in sailing if r.start == start] or sailing
    else:
        here = [r for r in sailing if r.start != R]   # a session does not begin in Russia
    usual = [r for r in here if not (r.arctic or r.troops) or r.start == R]
    return usual, [r for r in here if r not in usual]


def ports(route: Route, day: date) -> tuple[str, str]:
    """Where a convoy sails from and to."""
    america = "NEW YORK" if day >= NEW_YORK_FROM else "HALIFAX"
    if route.series == "PQ":
        return "REYKJAVIK", "MURMANSK"
    if route.series == "QP":
        return "MURMANSK", "REYKJAVIK"
    if route.series == "JW":
        return "LOCH EWE", "KOLA INLET"
    if route.series == "RA":
        return "KOLA INLET", "LOCH EWE"
    if route.series == "AT":
        return "NEW YORK", "LIVERPOOL"
    return (america, "LIVERPOOL") if route.eastbound else ("LIVERPOOL", america)


# ── Ships, convoys and the session ──────────────────────────────────────────

@dataclass
class Ship:
    name: str
    kind: str
    tons: int
    complement: int
    cargo: str = ""
    sunk: bool = False
    dead: int = 0
    came_with: str = ""       # the convoy she last arrived with, when she sails again
    rescued: bool | None = None   # sunk: did the escort stop for survivors (None: none to save)

    @property
    def description(self) -> str:
        return TYPES[self.kind]


@dataclass
class Convoy:
    route: Route
    number: int
    sailed: date
    origin: str
    port: str
    ships: list[Ship]

    @property
    def name(self) -> str:
        return f"{self.route.series} {self.number}"

    def day(self, turn: int, turns: int) -> date:
        """The date of something that happens on a turn."""
        return self.sailed + timedelta(days=round(turn * self.route.days / max(1, turns)))


@dataclass
class Loss:
    day: date
    convoy: str
    ship: Ship | None = None      # a ship lost
    u_boat: "Boat | None" = None  # or a U-boat sunk
    arctic: bool = False


@dataclass
class Session:
    """The convoys one visitor escorts, from the first game to walking away."""
    rng: random.Random
    day: date = FIRST_SAILING
    at: str = ""              # where the escort is: AMERICA, BRITAIN, RUSSIA ("" at first)
    games: int = 0
    began: date | None = None   # the first convoy's sailing
    ended: date | None = None   # the last one's arrival
    losses: list[Loss] = field(default_factory=list)
    names_used: set[str] = field(default_factory=set)      # sunk: never again
    arrived: list[tuple[Ship, str]] = field(default_factory=list)   # ship, and where
    signals: list[tuple[date, str]] = field(default_factory=list)   # one a convoy
    got_in: int = 0           # convoys that reached port
    lost: bool = False        # the last convoy lost every ship: the session is over

    def __post_init__(self) -> None:
        span = (LAST_START - FIRST_SAILING).days
        self.day = FIRST_SAILING + timedelta(days=self.rng.randint(0, span))

    def next_sailing(self, convoy: "Convoy") -> None:
        """The escort's next convoy sails a few days after this one arrives,
        from where it arrived."""
        self.began = self.began or convoy.sailed
        self.ended = convoy.sailed + timedelta(days=convoy.route.days)
        self.day = self.ended + timedelta(days=self.rng.randint(3, 8))
        self.at = convoy.route.end

    @property
    def war_over(self) -> bool:
        return self.day >= VE_DAY


def make_ship(kind: str, rng: random.Random, taken: set[str]) -> Ship:
    free = [n for n in NAMES[kind] if n not in taken]
    if free:
        name = rng.choice(free)
    else:
        name = next((f"EMPIRE {w}" for w in rng.sample(SPARE, len(SPARE))
                     if f"EMPIRE {w}" not in taken), f"EMPIRE {rng.randint(100, 999)}")
    taken.add(name)
    if kind == "merchant":
        return Ship(name, kind, rng.randint(30, 75) * 100 + rng.randint(0, 99), rng.randint(38, 55))
    if kind == "tanker":
        return Ship(name, kind, rng.randint(60, 105) * 100 + rng.randint(0, 99), rng.randint(40, 56))
    if kind == "liberty":
        return Ship(name, kind, rng.randint(7170, 7210), rng.randint(41, 44) + rng.randint(15, 25))
    if kind == "victory":
        return Ship(name, kind, rng.randint(7600, 7660), rng.randint(84, 96))
    return Ship(name, kind, rng.randint(110, 210) * 100, rng.randint(12, 30) * 100 + rng.randint(220, 380))


def cargo_for(ship: Ship, route: Route, rng: random.Random) -> str:
    if ship.kind == "troopship":
        return "TROOPS"
    if not route.eastbound:
        if ship.kind == "tanker":
            return BALLAST
        return rng.choice(CARGO["from russia" if route.arctic else "west"])
    if ship.kind == "tanker":
        return rng.choice(CARGO["oil"])
    return rng.choice(CARGO["russia"] if route.arctic else CARGO["east"])


def next_convoy(session: Session) -> Convoy:
    """The next convoy to sail, from the session's date."""
    rng, day = session.rng, session.day
    usual, rare = routes_for(day, session.at)
    route = rng.choice(rare) if rare and (not usual or rng.random() < RARE) else rng.choice(usual)
    origin, port = ports(route, day)
    kinds = ["merchant", "merchant", "tanker"]
    if route.series in ("HX", "ON", "PQ", "QP", "JW", "RA"):
        kinds += [k for k in ("liberty", "victory") if day >= SINCE[k]] * 2
    if route.troops:
        picks = ["troopship", rng.choice(["tanker"] + (["victory"] if day >= SINCE["victory"] else [])),
                 "tanker"]
    else:
        picks = [rng.choice(kinds) for _ in range(3)]
    ships: list[Ship] = []
    back = [(s, p) for s, p in session.arrived if p == origin and s.kind in picks
            and s.kind != "troopship"]
    if back and rng.random() < 0.5:
        ship, _ = rng.choice(back)
        session.arrived = [(s, p) for s, p in session.arrived if s is not ship]
        picks.remove(ship.kind)
        ship.sunk, ship.dead = False, 0
        ships.append(ship)
    taken = session.names_used | {s.name for s, _ in session.arrived} | {s.name for s in ships}
    ships += [make_ship(kind, rng, taken) for kind in picks]
    for ship in ships:
        ship.cargo = cargo_for(ship, route, rng)
    rng.shuffle(ships)
    return Convoy(route, convoy_number(route, day), day, origin, port, ships)


def gale_likely(convoy: Convoy) -> float:
    if convoy.route.arctic:
        return 0.6
    return 0.45 if convoy.sailed.month in (11, 12, 1, 2, 3) else 0.2


# ── The board ───────────────────────────────────────────────────────────────

def square_name(square: int) -> str:
    return f"{COLUMNS[square % SIZE]}{square // SIZE + 1}"


def neighbors(square: int) -> set[int]:
    """The squares around one, corners included."""
    row, col = divmod(square, SIZE)
    return {r * SIZE + c for r in range(row - 1, row + 2) for c in range(col - 1, col + 2)
            if 0 <= r < SIZE and 0 <= c < SIZE and (r, c) != (row, col)}


def placements(length: int) -> list[tuple[int, ...]]:
    """Every place a U-boat of a length can lie."""
    out = []
    for row in range(SIZE):
        for col in range(SIZE):
            if col + length <= SIZE:
                out.append(tuple(row * SIZE + col + i for i in range(length)))
            if row + length <= SIZE:
                out.append(tuple((row + i) * SIZE + col for i in range(length)))
    return out


PLACEMENTS = {length: placements(length) for length in set(LENGTHS)}


def reader(variant: str = "us"):
    """A function that reads a square from what was typed, or None. It
    forgives a forgotten FIGS (BR: B4) and a FIGS left on (?4: B4)."""
    table = table_for(variant).values()
    as_letter = {fig: ltr for ltr, fig in table if fig and ltr.isalpha()}   # ? -> B, 3 -> E
    as_figure = {ltr: fig for ltr, fig in table if fig and fig.isdigit()}   # R -> 4

    def column(ch: str) -> int | None:
        ch = as_letter.get(ch, ch)
        return COLUMNS.index(ch) if ch in COLUMNS else None

    def row(ch: str) -> int | None:
        ch = as_figure.get(ch, ch)
        return int(ch) - 1 if ch.isdigit() and 1 <= int(ch) <= SIZE else None

    def read(text: str) -> int | None:
        text = "".join(text.upper().split())
        if len(text) != 2:
            return None
        a, b = text
        if column(a) is not None and row(b) is not None:
            return row(b) * SIZE + column(a)
        if a.isdigit() and row(a) is not None and column(b) is not None:  # row first, 4B
            return row(a) * SIZE + column(b)
        return None

    return read


@dataclass
class Boat:
    squares: tuple[int, ...]
    clock: int
    hits: set[int] = field(default_factory=set)
    type: str = "VIIC"
    crew: int = 48
    dead: int = 0

    @property
    def sunk(self) -> bool:
        return set(self.squares) <= self.hits


@dataclass
class Event:
    """What happened: kind is miss, near, hit, sunk, periscope (row),
    torpedo (ship), away, port (turns left), all_sunk, arrived or lost."""
    kind: str
    square: int = -1
    row: int = 0
    ship: Ship | None = None
    left: int = 0


class Game:
    def __init__(self, rng: random.Random, u_boats: int = 2, convoy: Convoy | None = None,
                 gale: bool | None = None, turns: int = 0, level: int = 0):
        self.rng = rng
        self.convoy = convoy or next_convoy(Session(rng))
        self.ships = self.convoy.ships
        self.gale = rng.random() < gale_likely(self.convoy) if gale is None else gale
        self.turns = turns or self.convoy.route.turns
        self.turns_left = self.turns
        self.fired: dict[int, str] = {}    # square: hit, near or miss, as reported
        self.boats: list[Boat] = []
        self.level = level                 # convoys escorted before this one, in the session
        more = (1 if self.convoy.route.arctic else 0) + (1 if level >= MORE_FROM else 0)
        count = max(1, min(len(LENGTHS), u_boats + more))
        self.faster = min(FASTEST, int(FASTER * level))
        for length, clock in zip(LENGTHS[:count], START_CLOCKS):
            boat = Boat(self.hiding_place(length), clock - self.faster)
            boat.type, boat.crew = (("VIIC", rng.randint(44, 52)) if rng.random() < 0.75
                                    else ("IXC", rng.randint(48, 56)))
            self.boats.append(boat)
        self.losses: list[Loss] = []
        self.over = False

    # The state ----------------------------------------------------------

    def afloat(self) -> list[Boat]:
        return [b for b in self.boats if not b.sunk]

    def ships_left(self) -> list[Ship]:
        return [s for s in self.ships if not s.sunk]

    @property
    def shots(self) -> int:
        return len(self.fired)

    def today(self) -> date:
        return self.convoy.day(self.turns - self.turns_left + 1, self.turns)

    def hiding_place(self, length: int, moving: Boat | None = None) -> tuple[int, ...]:
        """A place for a U-boat clear of the others (corners too) and, for
        one slipping away, of every square already fired at (one there
        could never be found)."""
        taken: set[int] = set()
        for boat in self.boats:
            if boat is not moving and not boat.sunk:
                for square in boat.squares:
                    taken |= {square} | neighbors(square)
        if moving:
            taken |= set(self.fired)
        free = [p for p in PLACEMENTS[length] if not taken & set(p)]
        if not free:
            return moving.squares if moving else self.rng.choice(PLACEMENTS[length])
        return self.rng.choice(free)

    # A turn -------------------------------------------------------------

    def fire(self, square: int) -> list[Event]:
        """Fire at a square not fired at before. The events, in order."""
        assert not self.over and square not in self.fired
        events: list[Event] = []
        target = next((b for b in self.afloat() if square in b.squares), None)
        if target:
            self.fired[square] = "hit"
            target.hits.add(square)
            if target.sunk:
                self.record_sinking(target)
                events.append(Event("sunk", square, left=len(self.afloat())))
            else:
                target.clock += HIT_DELAY
                events.append(Event("hit", square))
        elif (any(neighbors(square) & set(b.squares) for b in self.afloat())
              and (not self.gale or self.rng.random() < GALE_HEARING)):
            self.fired[square] = "near"
            events.append(Event("near", square))
        else:
            self.fired[square] = "miss"
            events.append(Event("miss", square))
        if not self.afloat():
            self.over = True
            return events + [Event("all_sunk")]
        return events + self.tick()

    def stand_by(self, ship: Ship) -> list[Event]:
        """Stop for a torpedoed ship's survivors: most of those who would
        have died are picked up, but a turn passes without a shot, and the
        U-boats' clocks run on. The turn's events."""
        assert ship.sunk and ship.rescued is None
        ship.rescued = True
        left = self.rng.uniform(0.45, 0.75) if self.convoy.route.arctic else self.rng.uniform(0.15, 0.45)
        ship.dead = round(ship.dead * left)
        return [] if self.over else self.tick()

    def steam_on(self, ship: Ship) -> None:
        assert ship.sunk and ship.rescued is None
        ship.rescued = False

    def tick(self) -> list[Event]:
        """The rest of a turn: the U-boats' clocks, and the way to port."""
        events: list[Event] = []
        for boat in self.afloat():
            boat.clock -= 1
            if boat.clock <= 0:
                ship = self.rng.choice(self.ships_left())
                self.sink(ship)
                events.append(Event("torpedo", ship=ship))
                if not self.ships_left():
                    self.over = True
                    return events + [Event("lost")]
                boat.squares, boat.hits = self.hiding_place(len(boat.squares), boat), set()
                boat.clock = max(4, RELOAD - self.faster)
                events.append(Event("away"))
            elif boat.clock == 1:
                unhit = [s for s in boat.squares if s not in boat.hits] or list(boat.squares)
                events.append(Event("periscope", row=self.rng.choice(unhit) // SIZE + 1))

        self.turns_left -= 1
        if self.turns_left <= 0:
            self.over = True
            events.append(Event("arrived"))
        elif self.turns_left <= 3 or self.turns_left == self.turns // 2:
            events.append(Event("port", left=self.turns_left))
        return events

    def sink(self, ship: Ship) -> None:
        """A ship torpedoed: how many of her people are lost if the escort
        steams on (stand_by saves most of them)."""
        rng = self.rng
        if ship.kind == "troopship":
            share = rng.uniform(0.05, 0.35)
        elif rng.random() < {"tanker": 0.25, "merchant": 0.1}.get(ship.kind, 0.08):
            share = 1.0                                   # lost with all hands
        else:
            share = rng.uniform(*{"tanker": (0.2, 0.9)}.get(ship.kind, (0.1, 0.6)))
        if self.gale and share < 1:
            share = min(0.95, share + 0.15)
        if self.convoy.route.arctic and share < 1:
            share = min(0.98, share + 0.25)               # minutes, in that water
        ship.sunk = True
        ship.dead = round(ship.complement * share)
        self.losses.append(Loss(self.today(), self.convoy.name, ship=ship,
                                arctic=self.convoy.route.arctic))

    def record_sinking(self, boat: Boat) -> None:
        rng = self.rng
        survivors = 0 if rng.random() < 0.55 else rng.randint(1, min(20, boat.crew - 1))
        boat.dead = boat.crew - survivors
        self.losses.append(Loss(self.today(), self.convoy.name, u_boat=boat,
                                arctic=self.convoy.route.arctic))

    # The ending ---------------------------------------------------------

    def grade(self) -> str:
        left = len(self.ships_left())
        troops_lost = any(s.sunk and s.kind == "troopship" for s in self.ships)
        if left == 0:
            return "CONVOY LOST."
        if troops_lost or left == 1:
            return "HEAVY LOSSES."
        return "CONVOY ARRIVES. WELL DONE." if left == 2 else "CONVOY INTACT. COMMENDATION."

    def signal(self) -> tuple[date, str]:
        """The convoy's signal to the Admiralty, for the record: when, and
        what became of it."""
        convoy = self.convoy
        sunk = len(self.boats) - len(self.afloat())
        fight = (f"U-BOATS SUNK {sunk} OF {len(self.boats)}, {self.shots} "
                 f"SHOT{'S' if self.shots != 1 else ''}.")
        if not self.over:
            return self.today(), f"CONVOY {convoy.name}: THE ESCORT TURNED FOR HOME. {fight}"
        left = len(self.ships_left())
        if not left:
            last = max((loss.day for loss in self.losses if loss.ship), default=self.today())
            return last, f"CONVOY {convoy.name} LOST. {fight}"
        return (convoy.day(self.turns, self.turns),
                f"CONVOY {convoy.name} ARRIVED {convoy.port}, {left} OF {len(self.ships)} "
                f"SHIPS. {fight} {self.grade()}")


# ── What the Teletype types ─────────────────────────────────────────────────

def chart(game: Game) -> list[str]:
    """The shots so far: X a hit, O ASDIC contact, - a miss."""
    marks = {"hit": "X", "near": "O", "miss": "-"}
    lines = ["  " + " ".join(COLUMNS)]
    for row in range(SIZE):
        lines.append(f"{row + 1} " + " ".join(marks.get(game.fired.get(row * SIZE + c, ""), ".")
                                             for c in range(SIZE)))
    return lines


def ship_line(ship: Ship) -> str:
    """A ship as the convoy sails: what she carries, and how many aboard."""
    if ship.kind == "troopship":
        aboard = f"{ship.complement:,} TROOPS AND CREW."
    else:
        aboard = f"{ship.cargo}. {ship.complement:,} ABOARD."
    back = f" IN WITH {ship.came_with} LAST TIME." if ship.came_with else ""
    return f"{ship.name}, {ship.description}, {ship.tons:,} TONS: {aboard}{back}"


def plural(count: int, word: str, many: str = "") -> str:
    """'1 SURVIVOR', '6 SURVIVORS', '1 LIFE', '57 LIVES'."""
    return f"{count:,} {word if count == 1 else many or word + 'S'}"


def torpedo_line(ship: Ship) -> str:
    """A ship hit. Unless she is lost with all hands, there are men in the
    water, and the escort must choose (rescue_line says what came of it)."""
    if ship.kind == "troopship":
        what = f"TORPEDO. {ship.name} IS SINKING WITH {ship.complement:,} ABOARD."
    elif ship.cargo == BALLAST:
        what = f"TORPEDO. {ship.name} GOES DOWN."
    else:
        what = f"TORPEDO. {ship.name} GOES DOWN WITH HER {ship.cargo}."
    if ship.dead >= ship.complement:
        return f"{what} LOST WITH ALL HANDS, {ship.complement:,} MEN."
    return f"{what} MEN IN THE WATER."


def needs_rescue(ship: Ship) -> bool:
    return ship.sunk and ship.rescued is None and ship.dead < ship.complement


def lost_of(ship: Ship) -> str:
    if ship.dead == 0:
        return f"ALL {ship.complement:,} ARE SAVED."
    verb = "IS" if ship.dead == 1 else "ARE"
    return f"{ship.dead:,} OF {ship.complement:,} {verb} LOST."


def rescue_line(ship: Ship, picked_up: int) -> str:
    if ship.rescued:
        return f"THE ESCORT STOPS AND PICKS UP {picked_up:,}. {lost_of(ship)}"
    return f"THE ESCORT STEAMS ON. {lost_of(ship)}"


def wording(event: Event, game: Game) -> str:
    """One event as the Teletype types it."""
    where = square_name(event.square) if event.square >= 0 else ""
    port = game.convoy.port
    if event.kind == "miss":
        return f"{where} MISS."
    if event.kind == "near":
        return f"{where} MISS. ASDIC CONTACT."
    if event.kind == "hit":
        return f"{where} HIT. U-BOAT DAMAGED."
    if event.kind == "sunk":
        more = {0: "", 1: " ONE MORE OUT THERE."}.get(event.left, f" {event.left} MORE OUT THERE.")
        return f"{where} HIT. U-BOAT SUNK.{more}"
    if event.kind == "periscope":
        return f"PERISCOPE SIGHTED, ROW {event.row}."
    if event.kind == "torpedo":
        return torpedo_line(event.ship)
    if event.kind == "away":
        return "THE U-BOAT DIVES AND SLIPS AWAY."
    if event.kind == "port":
        return f"{port} IN {event.left} TURN{'S' if event.left != 1 else ''}."
    if event.kind == "all_sunk":
        return f"THE LAST U-BOAT IS SUNK. THE CONVOY SAILS ON TO {port} UNHARMED."
    if event.kind == "arrived":
        return f"{port}. THE CONVOY IS IN."
    if event.kind == "lost":
        return "THE CONVOY IS LOST."
    return ""


def loss_entry(loss: Loss) -> str:
    """One entry of the record, as the loss lists wrote them."""
    sea = "ARCTIC OCEAN" if loss.arctic else "NORTH ATLANTIC"
    if loss.ship:
        ship = loss.ship
        cargo = {"TROOPS": "", BALLAST: " IN BALLAST."}.get(ship.cargo, f" CARGO {ship.cargo}.")
        if ship.dead >= ship.complement:
            people = f"COMPLEMENT {ship.complement:,} ({ship.dead:,} DEAD). LOST WITH ALL HANDS."
        else:
            people = (f"COMPLEMENT {ship.complement:,} ({ship.dead:,} DEAD AND "
                      f"{plural(ship.complement - ship.dead, 'SURVIVOR')}).")
        rescue = {True: " SURVIVORS PICKED UP BY THE ESCORT.",
                  False: " NO ATTEMPT WAS MADE TO PICK UP SURVIVORS."}.get(ship.rescued, "")
        return (f"{ship.description} {ship.name} ({ship.tons:,}T), CONVOY {loss.convoy}, "
                f"SUNK BY U-BOAT, {sea}.{cargo} {people}{rescue}")
    boat = loss.u_boat
    survivors = boat.crew - boat.dead
    people = "ALL HANDS" if not survivors else plural(survivors, "SURVIVOR")
    return f"U-BOAT, TYPE {boat.type}, CONVOY {loss.convoy}. {boat.dead} DEAD, {people}."


def totals(losses: list[Loss], lead: str = "THIS SESSION") -> str:
    """'THIS SESSION: 2 SHIPS LOST, 57 LIVES. 3 U-BOATS SUNK, 132 LIVES.'"""
    ships = [loss.ship for loss in losses if loss.ship]
    boats = [loss.u_boat for loss in losses if loss.u_boat]
    if not ships and not boats:
        return ""
    return (f"{lead}: {plural(len(ships), 'SHIP')} LOST, "
            f"{plural(sum(s.dead for s in ships), 'LIFE', 'LIVES')}. "
            f"{plural(len(boats), 'U-BOAT')} SUNK, "
            f"{plural(sum(b.dead for b in boats), 'LIFE', 'LIVES')}.")


def roll(losses: list[Loss]) -> list[tuple[str, str]]:
    """The session's record as (date, entry) rows: ships lost, U-boats
    sunk, and the totals. Empty if nothing was lost on either side."""
    ships = [loss for loss in losses if loss.ship]
    boats = [loss for loss in losses if loss.u_boat]
    rows: list[tuple[str, str]] = []
    if ships:
        rows.append(("", "SHIPS LOST THIS SESSION"))
        rows += [(month_day(loss.day, pad=True), loss_entry(loss)) for loss in ships]
    if boats:
        if rows:
            rows.append(("", ""))
        rows.append(("", "U-BOATS SUNK THIS SESSION"))
        rows += [(month_day(loss.day, pad=True), loss_entry(loss)) for loss in boats]
    if rows:
        rows.append(("", ""))
        rows.append(("", totals(losses)))
        if ships:
            rows.append(("", "THEY HAVE NO GRAVE BUT THE SEA."))
    return rows


# ── The program ─────────────────────────────────────────────────────────────

class WolfpackProgram(Program):
    key = "U"
    title = "WOLFPACK: ESCORT THE CONVOY"

    def run(self, tty: Teletype) -> None:
        session = Session(random.Random())
        while True:
            if not self.play_one(tty, session):
                return
            if session.lost:
                tty.paragraph("THE ADMIRALTY RELIEVES YOU OF COMMAND.")
                self.print_record(tty, session)
                return
            if session.war_over:
                tty.newline()
                tty.paragraph("MAY 8 1945. THE WAR IN EUROPE IS OVER. THE CONVOYS SAIL ON, "
                              "LIT UP AT NIGHT, AND NO ONE IS WAITING FOR THEM.")
                self.print_record(tty, session)
                return
            answer = tty.read_line("CONTINUE? Y OR N: ",
                                   timeout=self.settings.get("idle_timeout", 300))
            if answer is None:
                return                      # walked away: no record typed to an empty room
            if not answer.startswith("Y"):
                self.print_record(tty, session)
                return

    def print_record(self, tty: Teletype, session: Session) -> None:
        """The session's whole record, between tear lines, to take home:
        the signals (report), then the losses on both sides (roll). Not
        printed if no convoy got in and nothing was lost."""
        if not session.got_in and not session.losses:
            return
        rows: list[tuple[str, str]] = []
        if self.settings.get("report", True) and session.signals:
            rows.append(("", "SIGNALS TO ADMIRALTY"))
            rows += [(month_day(day, pad=True), text) for day, text in session.signals]
        losses = roll(session.losses) if self.settings.get("roll", True) else []
        if rows and losses:
            rows.append(("", ""))
        rows += losses
        if not rows:
            return
        from ..text import stamp
        tty.newline()
        tty.tear_top()
        tty.paragraph("RECORD OF THE ESCORT")
        if session.began and session.ended:
            tty.paragraph(f"{month_day(session.began)} TO {month_day(session.ended)}, "
                          f"{session.games} CONVOY{'S' if session.games != 1 else ''}")
        tty.newline()
        for when, entry in rows:
            if when:
                tty.paragraph(f"{when}  {entry}", "", " " * (len(when) + 2))
            elif entry:
                tty.paragraph(entry)
            else:
                tty.newline()
        tty.newline()
        tty.line(f"{stamp()}  {self.config['station']['name']}")
        tty.tear(self.settings.get("feed_lines", 6))
        tty.ring("done")

    def play_one(self, tty: Teletype, session: Session) -> bool:
        """One convoy. False if the visitor walked away."""
        timeout = self.settings.get("idle_timeout", 300)
        convoy = next_convoy(session)
        game = Game(session.rng, int(self.settings.get("u_boats", 2)), convoy,
                    turns=int(self.settings.get("turns", 0)), level=session.games)
        first = session.games == 0
        session.games += 1
        read = reader(getattr(tty.rx, "variant", "us"))
        tty.newline()
        tty.paragraph(f"{'WOLFPACK. ' if first else ''}{month_day(convoy.sailed)}. CONVOY "
                      f"{convoy.name}, {convoy.origin} TO {convoy.port} AT {convoy.route.knots} "
                      f"KNOTS: {convoy.port} IN {game.turns} TURNS. YOUR ESCORT GUARDS THREE OF "
                      "ITS SHIPS:")
        for ship in convoy.ships:
            tty.paragraph(ship_line(ship), "  ", "    ")
        count = {1: "ONE U-BOAT IS", 2: "TWO U-BOATS ARE", 3: "A WOLFPACK OF THREE IS"}
        weather = ("GALE. HEAVY SEAS MAKE ASDIC UNRELIABLE." if game.gale else
                   "FAIR." if not convoy.route.arctic else "COLD AND CLEAR.")
        tty.paragraph(f"{count[len(game.boats)]} WAITING. WEATHER: {weather}")
        if first:
            tty.paragraph("FIRE AT A SQUARE, A1 TO H8. ASDIC CONTACT MEANS A U-BOAT IS IN A "
                          "SQUARE NEXT TO YOUR SHOT. STOPPING FOR SURVIVORS COSTS A TURN. EACH CONVOY "
                          "IS HARDER THAN THE LAST; LOSE ONE AND YOUR COMMAND ENDS. M PRINTS YOUR "
                          "SHOTS. A BLANK LINE GIVES UP.")
            for line in chart(game):
                tty.line(line)
        while not game.over:
            answer = tty.read_line("FIRE AT: ", timeout=timeout)
            if answer is None:
                tty.line(IDLE_MESSAGE)
                return False
            if not answer.strip():
                tty.line("THE ESCORT TURNS FOR HOME.")
                break
            if answer.strip().upper() in ("M", "MAP", "?"):
                for line in chart(game):
                    tty.line(line)
                continue
            square = read(answer)
            if square is None:
                tty.line("A SQUARE FROM A1 TO H8, PLEASE. M PRINTS YOUR SHOTS.")
                continue
            if square in game.fired:
                tty.line(f"ALREADY FIRED AT {square_name(square)}.")
                continue
            events = deque(game.fire(square))
            while events:
                event = events.popleft()
                if event.kind == "periscope":
                    tty.ring("attention")
                elif event.kind == "torpedo":
                    tty.ring("alarm")
                tty.paragraph(wording(event, game))
                if event.kind == "torpedo" and needs_rescue(event.ship):
                    stop = self.ask_rescue(tty, timeout)
                    if stop is None:
                        tty.line(IDLE_MESSAGE)
                        return False
                    ship, before = event.ship, event.ship.dead
                    if stop:
                        events.extend(game.stand_by(ship))   # a turn, and what it brings
                    else:
                        game.steam_on(ship)
                    tty.paragraph(rescue_line(ship, before - ship.dead))
        self.record(session, game)
        session.next_sailing(convoy)
        self.ending(tty, session, game)
        return True

    @staticmethod
    def ask_rescue(tty: Teletype, timeout: int) -> bool | None:
        """Y stops for survivors, N steams on; None: walked away."""
        while True:
            answer = tty.read_line("STOP FOR SURVIVORS? Y OR N: ", timeout=timeout)
            if answer is None:
                return None
            if answer.strip()[:1] in ("Y", "N"):
                return answer.strip()[0] == "Y"

    @staticmethod
    def record(session: Session, game: Game) -> None:
        session.losses += game.losses
        session.signals.append(game.signal())
        session.lost = game.over and not game.ships_left()
        session.names_used |= {s.name for s in game.ships if s.sunk}
        if game.over and game.ships_left():   # the convoy got in: her ships may sail again
            session.got_in += 1
            for ship in game.ships_left():
                ship.came_with = game.convoy.name
                session.arrived.append((ship, game.convoy.port))

    def ending(self, tty: Teletype, session: Session, game: Game) -> None:
        """The grade, and the running count; the signal waits for the record."""
        tty.newline()
        if game.over and len(game.ships_left()) >= 2:
            tty.ring("win")
        tty.line(game.grade() if game.over else "THE CONVOY SAILS ON WITHOUT YOU.")
        so_far = totals(session.losses, "SO FAR")
        if so_far and self.settings.get("roll", True):
            tty.paragraph(so_far)
