"""WEATHER REPORT: the station's town, then any US town a visitor asks for."""

import copy
import unittest
from functools import partial
from unittest import mock

from ttystation.baudot import BaudotCodec
from ttystation.config import DEFAULTS
from ttystation.programs import weather
from ttystation.programs.weather import WeatherProgram, state_name, us_towns
from ttystation.terminal import Teletype

from .test_core import KeyboardLink


def town(name, region, country="US", lat=40.0, lon=-90.0):
    return {"name": name, "region": region, "country": country, "latitude": lat, "longitude": lon}


SPRINGFIELDS = [town("Springfield", "Illinois", lat=39.8), town("Springfield", "Missouri", lat=37.2),
                town("Springfield", "Massachusetts", lat=42.1), town("Springfield", "Missouri", lat=37.1),
                town("Springfield", "Tasmania", "AU")]
PLACES = {"Springfield": SPRINGFIELDS,
          "Portland": [town("Portland", "Oregon", lat=45.5), town("Portland", "Maine", lat=43.7)],
          "Kansas City": [town("Kansas City", "Missouri", lat=39.1), town("Kansas City", "Kansas", lat=39.11)],
          "London": [town("London", "England", "GB")],
          "Boise": [town("Boise", "Idaho", lat=43.6)]}


def find(name):
    return PLACES.get(name, [])


def periods(lat, lon, *args, **kwargs):
    return [{"name": f"PERIOD {n}", "detailedForecast": f"FAIR AT {lat:.1f}. NUMBER {n}."}
            for n in range(1, 6)]


class TownTests(unittest.TestCase):
    def test_states(self):
        self.assertEqual(state_name("MO"), "MISSOURI")
        self.assertEqual(state_name("mo."), "MISSOURI")
        self.assertEqual(state_name("NEW YORK"), "NEW YORK")
        self.assertEqual(state_name("ENGLAND"), "")

    def test_towns(self):
        names = [(t["name"], t["region"]) for t in us_towns("SPRINGFIELD", find)]
        self.assertEqual(names, [("Springfield", "Illinois"), ("Springfield", "Missouri"),
                                 ("Springfield", "Massachusetts")])          # one each, US only
        self.assertEqual([t["region"] for t in us_towns("PORTLAND, OR", find)], ["Oregon"])
        self.assertEqual([t["region"] for t in us_towns("PORTLAND MAINE", find)], ["Maine"])
        self.assertEqual([t["region"] for t in us_towns("KANSAS CITY MO", find)], ["Missouri"])
        self.assertEqual([t["region"] for t in us_towns("kansas city, kansas", find)], ["Kansas"])
        self.assertEqual(us_towns("LONDON", find), [])
        self.assertEqual(us_towns("PORTLAND, ENGLAND", find), [])
        self.assertEqual(us_towns("", find), [])

    def test_towns_not_airports_and_the_name_as_typed(self):
        found = [town("Kansas City", "Missouri"), dict(town("Kansas City Zoo", "Missouri"), kind="PPL"),
                 dict(town("Kansas City International Airport", "Missouri"), kind="AIRP"),
                 dict(town("Bryson", "Missouri"), kind="PPL")]
        self.assertEqual([t["name"] for t in us_towns("KANSAS CITY", lambda name: found)],
                         ["Kansas City"])
        near = [dict(town("Saint Louis", "Michigan"), kind="PPL")]
        self.assertEqual([t["name"] for t in us_towns("ST LOUIS", lambda name: near)],
                         ["Saint Louis"])                       # nothing exact: the nearest


class ProgramTests(unittest.TestCase):
    def run_weather(self, typed, fail_home=False, lookup=find, **settings):
        config = copy.deepcopy(DEFAULTS)
        config["weather"].update(idle_timeout=1, **settings)
        link = KeyboardLink(typed)
        calls = []

        def forecast(lat, lon, *args, **kwargs):
            calls.append((lat, lon))
            if fail_home and len(calls) == 1:
                raise OSError("down")
            return periods(lat, lon)

        with mock.patch.object(weather, "fetch_forecast", forecast), \
                mock.patch.object(weather, "find_places", lookup):
            WeatherProgram(config["weather"], config, {}).run(
                Teletype(link, partial(BaudotCodec), width=72))
        self.calls = calls
        return BaudotCodec().decode(bytes(link.sent)).replace("\r", "")

    def test_home_then_another_town(self):
        out = self.run_weather(["", "SPRINGFIELD", "2", "BOISE", ""])   # CAR RET: home
        home, rest = out.split("ANOTHER TOWN?", 1)
        self.assertIn("FORECAST FOR SAN JOSE, CALIF.", home)
        self.assertEqual(home.count("PERIOD "), 3)                     # periods
        self.assertIn("1  SPRINGFIELD, ILLINOIS", rest)
        self.assertIn("2  SPRINGFIELD, MISSOURI", rest)
        self.assertIn("FORECAST FOR SPRINGFIELD, MISSOURI", rest)
        self.assertIn("FAIR AT 37.2.", rest)
        self.assertIn("FORECAST FOR BOISE, IDAHO", rest)               # one match: no question
        self.assertEqual(rest.count("NUMBER, OR CAR RET"), 1)
        self.assertEqual(rest.count("PERIOD "), 4)                     # other_periods, twice
        self.assertEqual(out.count("- 30 -"), 1)
        self.assertEqual(out.count("TEAR HERE"), 1)                    # one keepsake, at the end
        self.assertLess(out.index("FORECAST FOR BOISE"), out.index("TEAR HERE"))

    def test_the_letters_row_for_a_number(self):
        out = self.run_weather(["Y", "SPRINGFIELD", "E", ""])                # E is 3 on the figures row
        self.assertIn("FORECAST FOR SPRINGFIELD, MASSACHUSETTS", out)

    def test_nothing_found_or_not_chosen(self):
        out = self.run_weather(["", "LONDON", "SPRINGFIELD", "", ""])
        self.assertIn("NO US TOWN BY THAT NAME. THE WEATHER SERVICE COVERS US TOWNS ONLY.",
                      " ".join(out.split()))
        self.assertEqual(out.count("FORECAST FOR"), 1)                  # home only
        self.assertEqual(out.count("ANOTHER TOWN?"), 3)                 # asked again each time

    def test_lookup_down(self):
        def down(name):
            raise OSError("no answer")
        out = self.run_weather(["", "BOISE", ""], lookup=down)
        self.assertIn("THE TOWN LOOKUP IS NOT ANSWERING.", out)
        self.assertIn("- 30 -", out)

    def test_walking_away(self):
        out = self.run_weather([])                           # before choosing: nothing printed
        self.assertNotIn("FORECAST FOR", out)
        self.assertNotIn("TEAR HERE", out)
        out = self.run_weather(["Y"])                        # after a forecast: the page ends
        self.assertEqual(out.count("ANOTHER TOWN?"), 1)
        self.assertIn("TEAR HERE", out)

    def test_another_town_instead_of_home(self):
        out = self.run_weather(["BOISE", ""])
        self.assertIn("WEATHER FOR SAN JOSE, CALIF.? Y, OR ANOTHER TOWN:", out)
        self.assertNotIn("FORECAST FOR SAN JOSE", out)
        self.assertIn("FORECAST FOR BOISE, IDAHO", out)
        self.assertEqual(self.calls, [(43.6, -90.0)])
        self.assertIn("TEAR HERE", out)

    def test_no_then_which_town(self):
        out = self.run_weather(["N", "PORTLAND, OR", ""])
        self.assertIn("WHICH TOWN?", out)
        self.assertIn("FORECAST FOR PORTLAND, OREGON", out)
        self.assertNotIn("FORECAST FOR SAN JOSE", out)
        out = self.run_weather(["N", ""])                    # and then nothing: nothing printed
        self.assertNotIn("FORECAST FOR", out)
        self.assertNotIn("TEAR HERE", out)

    def test_home_down_asks_nothing(self):
        out = self.run_weather(["", "BOISE"], fail_home=True)
        self.assertIn("THE WEATHER SERVICE IS NOT ANSWERING.", out)
        self.assertNotIn("ANOTHER TOWN?", out)

    def test_turned_off(self):
        out = self.run_weather(["BOISE"], ask_other=False)
        self.assertNotIn("ANOTHER TOWN?", out)
        self.assertEqual(self.calls, [(37.3382, -121.8863)])
        self.assertIn("- 30 -", out)


if __name__ == "__main__":
    unittest.main()
