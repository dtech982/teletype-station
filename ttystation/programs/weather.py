"""Forecast from the National Weather Service (US locations, no API key)."""

from __future__ import annotations

import json
import logging
from typing import Callable

from ..net import fetch
from ..terminal import PrintStopped, Teletype
from ..text import stamp
from .base import Program

log = logging.getLogger(__name__)


def _get_json(url: str, timeout: float, user_agent: str, check=None) -> dict:
    return json.loads(fetch(url, timeout, user_agent, {"Accept": "application/geo+json"}, check))


def fetch_forecast(lat: float, lon: float, timeout: float, user_agent: str,
                   check: Callable[[], None] | None = None) -> list[dict]:
    point = _get_json(f"https://api.weather.gov/points/{lat:.4f},{lon:.4f}", timeout, user_agent, check)
    forecast = _get_json(point["properties"]["forecast"], timeout, user_agent, check)
    return forecast["properties"]["periods"]


class WeatherProgram(Program):
    key = "W"
    title = "WEATHER REPORT"

    def run(self, tty: Teletype) -> None:
        s = self.settings
        tty.line(f"FORECAST FOR {s['place']}")
        try:
            periods = fetch_forecast(s["latitude"], s["longitude"], s["timeout"], s["user_agent"],
                                     check=tty.check_stop)
        except PrintStopped:
            raise
        except Exception:
            log.exception("weather fetch failed")
            tty.line("THE WEATHER SERVICE IS NOT ANSWERING. PLEASE TRY AGAIN LATER.")
            return
        tty.line(f"ISSUED {stamp()}  NATIONAL WEATHER SERVICE")
        tty.newline()
        for period in periods[: s["periods"]]:
            tty.paragraph(f"{period['name']}: {period['detailedForecast']}")
            tty.newline()
        tty.line("- 30 -")
        tty.tear()
