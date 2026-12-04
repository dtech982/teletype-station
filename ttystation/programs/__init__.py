"""Menu programs. To add one, write a Program subclass and list it here."""

from __future__ import annotations

from .banner import BannerProgram
from .base import Program
from .baudotname import BaudotNameProgram
from .hangman import HangmanProgram
from .news import NewsProgram
from .numberguess import NumberGuessProgram
from .telegram import TelegramProgram
from .weather import WeatherProgram

REGISTRY: dict[str, type[Program]] = {
    "news": NewsProgram,
    "weather": WeatherProgram,
    "telegram": TelegramProgram,
    "hangman": HangmanProgram,
    "guess": NumberGuessProgram,
    "banner": BannerProgram,
    "baudot": BaudotNameProgram,
}


def load_programs(config: dict) -> list[Program]:
    programs: list[Program] = []
    seen: dict[str, str] = {}
    for name in config["station"]["programs"]:
        if name not in REGISTRY:
            raise SystemExit(f"Unknown program {name!r} in station.programs. Known: {', '.join(REGISTRY)}")
        program = REGISTRY[name](config.get(name, {}), config)
        if program.key in seen:
            raise SystemExit(f"Programs {seen[program.key]!r} and {name!r} both use key {program.key!r}")
        seen[program.key] = name
        programs.append(program)
    return programs
