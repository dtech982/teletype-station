"""Menu programs. To add one, write a Program subclass and list it here."""

from __future__ import annotations

from dataclasses import dataclass, field

from .about import AboutProgram
from .banner import BannerProgram
from .base import Program
from .baudotname import BaudotNameProgram
from .hangman import HangmanProgram
from .headline import HeadlineProgram
from .news import NewsProgram
from .numberguess import NumberGuessProgram
from .photo import PhotoProgram
from .telegram import TelegramProgram
from .telex import TelexProgram
from .ticker import TickerProgram
from .tictactoe import TicTacToeProgram
from .weather import WeatherProgram
from .wolfpack import WolfpackProgram

REGISTRY: dict[str, type[Program]] = {
    "about": AboutProgram,
    "news": NewsProgram,
    "weather": WeatherProgram,
    "telegram": TelegramProgram,
    "telex": TelexProgram,
    "hangman": HangmanProgram,
    "guess": NumberGuessProgram,
    "tictactoe": TicTacToeProgram,
    "ticker": TickerProgram,
    "headline": HeadlineProgram,
    "wolfpack": WolfpackProgram,
    "banner": BannerProgram,
    "baudot": BaudotNameProgram,
    "photo": PhotoProgram,
}


def load_programs(config: dict, services: dict | None = None) -> list[Program]:
    programs: list[Program] = []
    seen: dict[str, str] = {}
    for name in config["station"]["programs"]:
        if name not in REGISTRY:
            raise SystemExit(f"Unknown program {name!r} in station.programs. Known: {', '.join(REGISTRY)}")
        program = REGISTRY[name](config.get(name, {}), config, services)
        if program.key in seen:
            raise SystemExit(f"Programs {seen[program.key]!r} and {name!r} both use key {program.key!r}")
        seen[program.key] = name
        program.name = name
        programs.append(program)
    return programs


@dataclass
class Category:
    """A submenu: one line on the main menu that opens a short list."""
    key: str
    title: str
    items: list[Program] = field(default_factory=list)


def build_menu(config: dict, programs: list[Program]) -> list[Program | Category]:
    """Arrange the enabled programs as station.menu describes.

    A menu entry is a program name, or a table {key, title, programs} for a
    submenu. Programs that are not enabled are left out; a submenu left with
    one program shows that program directly, and an empty one disappears.
    Enabled programs the menu does not mention go at the end.
    """
    by_name = {getattr(p, "name", ""): p for p in programs}
    placed: set[str] = set()
    entries: list[Program | Category] = []

    def take(name: str) -> Program | None:
        if name not in REGISTRY:
            raise SystemExit(f"Unknown program {name!r} in station.menu. Known: {', '.join(REGISTRY)}")
        if name in placed or name not in by_name:
            return None
        placed.add(name)
        return by_name[name]

    for item in config["station"].get("menu") or []:
        if isinstance(item, str):
            program = take(item)
            if program:
                entries.append(program)
            continue
        try:
            key, title, names = str(item["key"]).strip().upper()[:1], item["title"], item["programs"]
        except (KeyError, TypeError):
            raise SystemExit(f"station.menu entry {item!r} needs key, title and programs") from None
        members = [p for p in (take(n) for n in names) if p]
        if len(members) == 1:
            entries.append(members[0])
        elif members:
            entries.append(Category(key, str(title).upper(), members))
    entries.extend(p for p in programs if getattr(p, "name", "") not in placed)

    keys: dict[str, str] = {}
    for entry in entries:
        if entry.key in keys:
            raise SystemExit(f"Main menu entries {keys[entry.key]!r} and {entry.title!r} "
                             f"both use key {entry.key!r}")
        keys[entry.key] = entry.title
    return entries
