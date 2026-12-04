"""Forecast from the National Weather Service (US locations, no API key)."""

from __future__ import annotations

import json
import logging
import urllib.request

from ..terminal import Teletype
from ..text import stamp
from .base import Program

log = logging.getLogger(__name__)


def _get_json(url: str, timeout: float, user_agent: str) -> dict:
    request = urllib.request.Request(
        url, headers={"User-Agent": user_agent, "Accept": "application/geo+json"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def fetch_forecast(lat: float, lon: float, timeout: float, user_agent: str) -> list[dict]:
    point = _get_json(f"https://api.weather.gov/points/{lat:.4f},{lon:.4f}", timeout, user_agent)
    forecast = _get_json(point["properties"]["forecast"], timeout, user_agent)
    return forecast["properties"]["periods"]


class WeatherProgram(Program):
    key = "W"
    title = "WEATHER REPORT"

    def run(self, tty: Teletype) -> None:
        s = self.settings
        tty.line(f"FORECAST FOR {s['place']}")
        try:
            periods = fetch_forecast(s["latitude"], s["longitude"], s["timeout"], s["user_agent"])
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
