"""Forecast from the National Weather Service (US locations, no API key).

The visitor is asked first: CAR RET (or Y) for the station's own town, or
the name of another US town (N asks which). Then they may ask for more
towns, one after another, each found by name with the free Open-Meteo
lookup (the one the operator's WEATHER PLACE setting uses); a blank line or
walking away ends it, under one tear line. A visitor's town never changes
the station's.
"""

from __future__ import annotations

import json
import logging
from typing import Callable

from ..net import fetch
from ..terminal import PrintStopped, Teletype
from ..text import stamp
from .base import Program

log = logging.getLogger(__name__)

STATES = {
    "AL": "ALABAMA", "AK": "ALASKA", "AZ": "ARIZONA", "AR": "ARKANSAS", "CA": "CALIFORNIA",
    "CO": "COLORADO", "CT": "CONNECTICUT", "DE": "DELAWARE", "DC": "DISTRICT OF COLUMBIA",
    "FL": "FLORIDA", "GA": "GEORGIA", "HI": "HAWAII", "ID": "IDAHO", "IL": "ILLINOIS",
    "IN": "INDIANA", "IA": "IOWA", "KS": "KANSAS", "KY": "KENTUCKY", "LA": "LOUISIANA",
    "ME": "MAINE", "MD": "MARYLAND", "MA": "MASSACHUSETTS", "MI": "MICHIGAN", "MN": "MINNESOTA",
    "MS": "MISSISSIPPI", "MO": "MISSOURI", "MT": "MONTANA", "NE": "NEBRASKA", "NV": "NEVADA",
    "NH": "NEW HAMPSHIRE", "NJ": "NEW JERSEY", "NM": "NEW MEXICO", "NY": "NEW YORK",
    "NC": "NORTH CAROLINA", "ND": "NORTH DAKOTA", "OH": "OHIO", "OK": "OKLAHOMA", "OR": "OREGON",
    "PA": "PENNSYLVANIA", "RI": "RHODE ISLAND", "SC": "SOUTH CAROLINA", "SD": "SOUTH DAKOTA",
    "TN": "TENNESSEE", "TX": "TEXAS", "UT": "UTAH", "VT": "VERMONT", "VA": "VIRGINIA",
    "WA": "WASHINGTON", "WV": "WEST VIRGINIA", "WI": "WISCONSIN", "WY": "WYOMING",
}
CHOICES = 5
# A number from the letters row, for a keyboard left in LTRS: Q W E R T are 1 to 5.
LETTER_FIGURES = {"Q": "1", "W": "2", "E": "3", "R": "4", "T": "5"}


def _get_json(url: str, timeout: float, user_agent: str, check=None) -> dict:
    return json.loads(fetch(url, timeout, user_agent, {"Accept": "application/geo+json"}, check))


def fetch_forecast(lat: float, lon: float, timeout: float, user_agent: str,
                   check: Callable[[], None] | None = None) -> list[dict]:
    point = _get_json(f"https://api.weather.gov/points/{lat:.4f},{lon:.4f}", timeout, user_agent, check)
    forecast = _get_json(point["properties"]["forecast"], timeout, user_agent, check)
    return forecast["properties"]["periods"]


def find_places(name: str) -> list[dict]:
    """Places by a town name, anywhere (the caller keeps the US ones)."""
    from ..wizard import geocode
    return geocode(name, count=20)


def state_name(text: str) -> str:
    """'MO', 'MO.' or 'MISSOURI' -> 'MISSOURI'; '' if it is not a state."""
    text = " ".join(text.upper().replace(".", " ").split())
    if text in STATES:
        return STATES[text]
    return text if text in STATES.values() else ""


def us_towns(typed: str, find: Callable[[str], list[dict]] = find_places) -> list[dict]:
    """US towns for what a visitor typed: 'SPRINGFIELD', 'PORTLAND, OR',
    'KANSAS CITY MISSOURI'. At most CHOICES, one per town and state."""
    words = typed.upper().replace(",", " , ").split()
    if "," in words:
        cut = words.index(",")
        tries = [(words[:cut], [w for w in words[cut + 1:] if w != ","])]
    else:   # the whole as a town, then the last word or two as its state
        tries = [(words, [])] + [(words[:-k], words[-k:]) for k in (1, 2) if len(words) > k]
    for name, region in tries:
        want = state_name(" ".join(region)) if region else ""
        if not name or (region and not want):
            continue
        towns, seen = [], set()
        for place in find(" ".join(name).title()):
            key = (place["name"].upper(), place["region"].upper())
            if (place["country"] != "US" or key in seen or (want and key[1] != want)
                    or not place.get("kind", "PPL").startswith("PPL")):   # towns, not airports
                continue
            seen.add(key)
            towns.append(place)
        same = [t for t in towns if t["name"].upper() == " ".join(name)]
        if same or towns:
            return (same or towns)[:CHOICES]   # the name as typed first, else the nearest
    return []


def place_name(place: dict) -> str:
    return f"{place['name']}, {place['region']}".upper()


class WeatherProgram(Program):
    key = "W"
    title = "WEATHER REPORT"

    def run(self, tty: Teletype) -> None:
        s = self.settings
        home = (s["place"], s["latitude"], s["longitude"], s["periods"])
        if not s.get("ask_other", True):
            if self.forecast(tty, *home):
                self.end(tty)
            return
        timeout = s.get("idle_timeout", 120)
        # CAR RET or Y: the station's town. A town's name: that town. N: ask which.
        typed = tty.read_line(f"WEATHER FOR {s['place']}? Y, OR ANOTHER TOWN: ", timeout=timeout)
        if typed is None:
            return                              # walked away: nothing printed
        typed = typed.strip()
        if typed in ("", "Y", "YES"):
            if not self.forecast(tty, *home):
                return
        elif typed in ("N", "NO"):
            typed = tty.read_line("WHICH TOWN? ", timeout=timeout)
            if not typed or not typed.strip():
                return
            if self.other_town(tty, typed, timeout) is False:
                return
        elif self.other_town(tty, typed, timeout) is False:
            return
        while True:
            typed = tty.read_line("ANOTHER TOWN? TYPE ITS NAME, OR CAR RET: ", timeout=timeout)
            if not typed or not typed.strip():
                break
            if self.other_town(tty, typed, timeout) is False:
                return
        self.end(tty)

    @staticmethod
    def end(tty: Teletype) -> None:
        tty.line("- 30 -")
        tty.tear()

    def other_town(self, tty: Teletype, typed: str, timeout: float) -> bool | None:
        """A visitor's town: True printed, None not found or not chosen,
        False the weather service did not answer."""
        place = self.choose(tty, typed, timeout)
        if not place:
            return None
        tty.newline()
        return self.forecast(tty, place_name(place), place["latitude"], place["longitude"],
                             self.settings.get("other_periods", 2))

    def forecast(self, tty: Teletype, place: str, lat: float, lon: float, periods: int) -> bool:
        """One town's forecast. False if the weather service did not answer."""
        s = self.settings
        tty.paragraph(f"FORECAST FOR {place}")
        try:
            found = fetch_forecast(lat, lon, s["timeout"], s["user_agent"], check=tty.check_stop)
        except PrintStopped:
            raise
        except Exception:
            log.exception("weather fetch failed")
            tty.line("THE WEATHER SERVICE IS NOT ANSWERING. PLEASE TRY AGAIN LATER.")
            return False
        tty.line(f"ISSUED {stamp()}  NATIONAL WEATHER SERVICE")
        tty.newline()
        for period in found[:periods]:
            tty.paragraph(f"{period['name']}: {period['detailedForecast']}")
            tty.newline()
        return True

    @staticmethod
    def choose(tty: Teletype, typed: str, timeout: float) -> dict | None:
        """The town the visitor means, asking which if there are several."""
        try:
            towns = us_towns(typed, find_places)
        except PrintStopped:
            raise
        except Exception as exc:
            log.warning("weather town lookup: %s", exc)
            tty.line("THE TOWN LOOKUP IS NOT ANSWERING. PLEASE TRY AGAIN LATER.")
            return None
        if not towns:
            tty.line("NO US TOWN BY THAT NAME. THE WEATHER SERVICE COVERS US TOWNS ONLY.")
            return None
        if len(towns) == 1:
            return towns[0]
        for n, town in enumerate(towns, 1):
            tty.paragraph(f"  {n}  {place_name(town)}", "", "     ")
        answer = (tty.read_line("NUMBER, OR CAR RET: ", timeout=timeout) or "").strip()
        answer = LETTER_FIGURES.get(answer, answer)
        if answer.isdigit() and 1 <= int(answer) <= len(towns):
            return towns[int(answer) - 1]
        return None
