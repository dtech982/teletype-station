from __future__ import annotations

from ..terminal import Teletype


class Program:
    """One entry on the station menu.

    key:   the letter a visitor types to choose it. Use letters, not digits:
           digits need the FIGS key on a Teletype keyboard.
    title: shown on the menu.
    """

    key = "?"
    title = "UNNAMED PROGRAM"

    def __init__(self, settings: dict, config: dict, services: dict | None = None):
        self.settings = settings  # this program's section of config.toml
        self.config = config      # the whole config, if needed
        self.services = services or {}  # shared objects from the station, e.g. the photo job board

    def run(self, tty: Teletype) -> None:
        raise NotImplementedError
