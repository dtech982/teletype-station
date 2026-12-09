"""Wolfpack: escort a convoy through a pack of hidden U-boats.

The visitor commands the escort of a convoy of three merchant ships bound for
Liverpool. Two U-boats (or one: [wolfpack] u_boats) lie hidden on a 6 by 6
grid, columns A to F and rows 1 to 6, each two squares long; they never
touch, not even corner to corner. Each turn the visitor fires at a square:

    FIRE AT: D4
    D4 MISS. ASDIC CONTACT.
    PERISCOPE SIGHTED, ROW 5.
    FIRE AT: C5
    C5 HIT. U-BOAT DAMAGED.

ASDIC CONTACT means a U-boat is in a square next to the shot (corners
count). Each U-boat has a hidden clock: when it runs out the U-boat
torpedoes a ship, then dives and slips away to a new hiding place, so what
was learned about it is lost. One turn before, a lookout sights its
periscope (and the bell rings once), so the visitor can go for it. A hit
puts a U-boat off its attack for a few turns.

The game ends when every U-boat is sunk, when the convoy reaches Liverpool
(after [wolfpack] turns shots), or when it is all sunk. A convoy that
arrives gets a signal to the Admiralty to take home, between tear lines.

Keys forgiven: a visitor who forgets FIGS types BR for B4 (on a Teletype
keyboard Q W E R T Y are the figures 1 to 6), and one whose keyboard is
still in FIGS from the last answer types ?4 (FIGS B is ?), and both are read
as B4. Row first (4B) works too. ? alone prints the shots so far.

The game itself (Game) prints nothing: fire() returns events, and the
program words them, so it can be played and tested without a Teletype.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from ..baudot import table_for
from ..terminal import Teletype
from .base import Program
from .games import IDLE_MESSAGE, play_again

SIZE = 6
COLUMNS = "ABCDEF"
LENGTH = 2           # squares in a U-boat
# The clocks, in turns: first attacks (one per U-boat), after an attack, and
# how far a hit puts a U-boat off. Tuned with tests/test_wolfpack.py's bots.
START_CLOCKS = (8, 11)
RELOAD = 7
HIT_DELAY = 4
TURNS = 16           # shots until the convoy reaches port (the default)
PORT = "LIVERPOOL"

SHIPS = ("ARDMORE", "BELLHAVEN", "CORVUS", "GLENROSS", "KITTIWAKE", "MARLOW STAR",
         "PENRITH", "SILVERDALE", "TREVOSE BAY", "DUNMORE", "LOCH AWE", "NORTHGATE")
CARGOES = ("WHEAT", "STEEL", "FUEL OIL", "BEEF", "TIMBER", "SUGAR", "TRUCKS", "AIRCRAFT PARTS",
           "COPPER", "FLOUR", "TINNED MILK", "MACHINE TOOLS")


def square_name(square: int) -> str:
    return f"{COLUMNS[square % SIZE]}{square // SIZE + 1}"


def neighbors(square: int) -> set[int]:
    """The squares around one, corners included."""
    row, col = divmod(square, SIZE)
    return {r * SIZE + c for r in range(row - 1, row + 2) for c in range(col - 1, col + 2)
            if 0 <= r < SIZE and 0 <= c < SIZE and (r, c) != (row, col)}


def placements() -> list[tuple[int, ...]]:
    """Every place a U-boat can lie."""
    out = []
    for row in range(SIZE):
        for col in range(SIZE):
            if col + LENGTH <= SIZE:
                out.append(tuple(row * SIZE + col + i for i in range(LENGTH)))
            if row + LENGTH <= SIZE:
                out.append(tuple((row + i) * SIZE + col for i in range(LENGTH)))
    return out


PLACEMENTS = placements()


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

    @property
    def sunk(self) -> bool:
        return set(self.squares) <= self.hits


@dataclass
class Ship:
    name: str
    cargo: str
    sunk: bool = False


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
    def __init__(self, rng: random.Random, u_boats: int = 2, turns: int = TURNS):
        self.rng = rng
        self.turns_left = turns
        self.turns = turns
        names = rng.sample(SHIPS, 3)
        self.ships = [Ship(name, cargo) for name, cargo in zip(names, rng.sample(CARGOES, 3))]
        self.convoy = f"HX {rng.randint(100, 299)}"
        self.fired: dict[int, bool] = {}   # square: hit
        self.boats: list[Boat] = []
        for clock in START_CLOCKS[:max(1, min(2, u_boats))]:
            self.boats.append(Boat(self.hiding_place(), clock))
        self.over = False

    # The state ----------------------------------------------------------

    def afloat(self) -> list[Boat]:
        return [b for b in self.boats if not b.sunk]

    def ships_left(self) -> list[Ship]:
        return [s for s in self.ships if not s.sunk]

    @property
    def shots(self) -> int:
        return len(self.fired)

    def hiding_place(self, moving: Boat | None = None) -> tuple[int, ...]:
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
        free = [p for p in PLACEMENTS if not taken & set(p)]
        if not free:
            return moving.squares if moving else self.rng.choice(PLACEMENTS)
        return self.rng.choice(free)

    # A turn -------------------------------------------------------------

    def fire(self, square: int) -> list[Event]:
        """Fire at a square not fired at before. The events, in order."""
        assert not self.over and square not in self.fired
        events: list[Event] = []
        target = next((b for b in self.afloat() if square in b.squares), None)
        self.fired[square] = target is not None
        if target:
            target.hits.add(square)
            if target.sunk:
                events.append(Event("sunk", square, left=len(self.afloat())))
            else:
                target.clock += HIT_DELAY
                events.append(Event("hit", square))
        elif any(neighbors(square) & set(b.squares) for b in self.afloat()):
            events.append(Event("near", square))
        else:
            events.append(Event("miss", square))
        if not self.afloat():
            self.over = True
            return events + [Event("all_sunk")]

        for boat in self.afloat():
            boat.clock -= 1
            if boat.clock <= 0:
                ship = self.rng.choice(self.ships_left())
                ship.sunk = True
                events.append(Event("torpedo", ship=ship))
                if not self.ships_left():
                    self.over = True
                    return events + [Event("lost")]
                boat.squares, boat.hits = self.hiding_place(boat), set()
                boat.clock = RELOAD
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

    # The ending ---------------------------------------------------------

    def grade(self) -> str:
        return {3: "CONVOY INTACT. COMMENDATION.", 2: "CONVOY ARRIVES. WELL DONE.",
                1: "HEAVY LOSSES."}.get(len(self.ships_left()), "CONVOY LOST.")

    def report(self) -> list[str]:
        """The signal to the Admiralty, for a convoy that got in."""
        sunk = len(self.boats) - len(self.afloat())
        arrived = [f"{s.name}, {s.cargo}." for s in self.ships_left()]
        lost = [f"{s.name}, {s.cargo}." for s in self.ships if s.sunk]
        lines = ["SIGNAL", "FROM ESCORT COMMANDER   TO ADMIRALTY",
                 f"CONVOY {self.convoy} ARRIVED {PORT}.",
                 f"U-BOATS SUNK {sunk} OF {len(self.boats)}. SHOTS FIRED {self.shots}.",
                 "ARRIVED: " + " ".join(arrived)]
        if lost:
            lines.append("LOST: " + " ".join(lost))
        lines.append(self.grade())
        return lines


def chart(game: Game) -> list[str]:
    """The shots so far: X a hit, - a miss."""
    marks = {s: "X" if hit else "-" for s, hit in game.fired.items()}
    lines = ["  " + " ".join(COLUMNS)]
    for row in range(SIZE):
        lines.append(f"{row + 1} " + " ".join(marks.get(row * SIZE + c, ".") for c in range(SIZE)))
    return lines


def wording(event: Event, game: Game) -> str:
    """One event as the Teletype types it."""
    where = square_name(event.square) if event.square >= 0 else ""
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
        ship = event.ship
        return f"TORPEDO. {ship.name} GOES DOWN WITH HER {ship.cargo}."
    if event.kind == "away":
        return "THE U-BOAT DIVES AND SLIPS AWAY."
    if event.kind == "port":
        return f"{PORT} IN {event.left} TURN{'S' if event.left != 1 else ''}."
    if event.kind == "all_sunk":
        return f"THE LAST U-BOAT IS SUNK. THE CONVOY SAILS ON TO {PORT} UNHARMED."
    if event.kind == "arrived":
        return f"{PORT}. THE CONVOY IS IN."
    if event.kind == "lost":
        return "THE CONVOY IS LOST."
    return ""


class WolfpackProgram(Program):
    key = "U"
    title = "WOLFPACK: ESCORT THE CONVOY"

    def run(self, tty: Teletype) -> None:
        while True:
            if not self.play_one(tty, random.Random()):
                return
            if not play_again(tty, self.settings.get("idle_timeout", 300)):
                return

    def play_one(self, tty: Teletype, rng: random.Random) -> bool:
        """One game. False if the visitor walked away."""
        timeout = self.settings.get("idle_timeout", 300)
        game = Game(rng, int(self.settings.get("u_boats", 2)), int(self.settings.get("turns", TURNS)))
        read = reader(getattr(tty.rx, "variant", "us"))
        count = {1: "A U-BOAT IS", 2: "2 U-BOATS ARE"}[len(game.boats)]
        tty.newline()
        tty.paragraph(f"WOLFPACK. CONVOY {game.convoy} IS {game.turns} TURNS FROM {PORT}, AND "
                      f"{count} WAITING. YOU COMMAND THE ESCORT. THE CONVOY: "
                      + ", ".join(f"{s.name} ({s.cargo})" for s in game.ships) + ".")
        tty.paragraph("FIRE AT A SQUARE, E.G. B4. ASDIC CONTACT MEANS A U-BOAT IS IN A SQUARE "
                      "NEXT TO YOUR SHOT. ? SHOWS YOUR SHOTS. A BLANK LINE GIVES UP.")
        for line in chart(game):
            tty.line(line)
        while not game.over:
            answer = tty.read_line("FIRE AT: ", timeout=timeout)
            if answer is None:
                tty.line(IDLE_MESSAGE)
                return False
            if not answer.strip():
                tty.line("THE ESCORT TURNS FOR HOME.")
                return True
            if answer.strip() == "?":
                for line in chart(game):
                    tty.line(line)
                continue
            square = read(answer)
            if square is None:
                tty.line("A SQUARE FROM A1 TO F6, PLEASE.")
                continue
            if square in game.fired:
                tty.line(f"ALREADY FIRED AT {square_name(square)}.")
                continue
            for event in game.fire(square):
                if event.kind == "periscope":
                    tty.ring("attention")
                elif event.kind == "torpedo":
                    tty.ring("alarm")
                tty.paragraph(wording(event, game))
        self.ending(tty, game)
        return True

    def ending(self, tty: Teletype, game: Game) -> None:
        tty.newline()
        if not game.ships_left():
            tty.line(f"CONVOY LOST. U-BOATS SUNK {len(game.boats) - len(game.afloat())} "
                     f"OF {len(game.boats)}, IN {game.shots} SHOTS.")
            return
        if len(game.ships_left()) >= 2:
            tty.ring("win")
        if not self.settings.get("report", True):
            tty.line(game.grade())
            return
        from ..text import stamp
        tty.tear_top()
        for line in game.report():
            tty.paragraph(line)
        tty.newline()
        tty.line(f"{stamp()}  {self.config['station']['name']}")
        tty.tear(self.settings.get("feed_lines", 6))
        tty.ring("done")
