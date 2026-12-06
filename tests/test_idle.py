"""Idle mode: the station goes on the wire when no one is at the machine."""

import copy
import time
import unittest
from datetime import datetime
from functools import partial
from unittest import mock

from ttystation.baudot import BaudotCodec
from ttystation.config import DEFAULTS
from ttystation.idle import IdleMode, WireItem, WireWatcher, parse_quiet_hours, same_story
from ttystation.programs.news import Story
from ttystation.station import Station
from ttystation.terminal import Teletype

from .test_core import FakeLink, KeyboardLink

WORLD = {"name": "WORLD", "url": "w"}
US = {"name": "US", "url": "u"}


def stories(*titles):
    return [Story(t, f"ABOUT {t}.") for t in titles]


class Feeds:
    """Stand-in wires: set .now[url] to what each wire carries."""

    def __init__(self):
        self.now = {"w": [], "u": []}

    def __call__(self, url, timeout, agent):
        return list(self.now[url])


class Clock:
    def __init__(self, t=10_000.0):
        self.t = t

    def __call__(self):
        return self.t


def watcher_with(feeds):
    return WireWatcher([WORLD, US], 5, "test", 300, fetch=feeds, clock=Clock())


class SameStoryTests(unittest.TestCase):
    def test_same_event_different_words(self):
        self.assertTrue(same_story("Earthquake strikes northern Japan, tsunami warning issued",
                                   "Tsunami warning after strong earthquake strikes northern Japan"))
        self.assertFalse(same_story("Earthquake strikes northern Japan",
                                    "Election results announced in Brazil"))
        self.assertFalse(same_story("New study", "New study"))  # too few words to tell

    def test_quiet_hours(self):
        self.assertEqual(parse_quiet_hours("22:00-07:00"), (1320, 420))
        self.assertIsNone(parse_quiet_hours(""))


class WatcherTests(unittest.TestCase):
    def test_first_reading_only_learns_what_is_there(self):
        feeds = Feeds()
        feeds.now["w"] = stories("OLD STORY ONE", "OLD STORY TWO")
        watcher = watcher_with(feeds)
        watcher.check()
        self.assertIsNone(watcher.take())
        feeds.now["w"] = stories("FRESH STORY ABOUT HARBOR BRIDGE", "OLD STORY ONE", "OLD STORY TWO")
        watcher.check()
        item = watcher.take()
        self.assertEqual((item.story.title, item.bulletin), ("FRESH STORY ABOUT HARBOR BRIDGE", False))
        watcher.check()
        self.assertIsNone(watcher.take())  # not printed twice

    def test_story_on_two_wires_is_a_bulletin_once(self):
        feeds = Feeds()
        watcher = watcher_with(feeds)
        watcher.check()
        feeds.now["w"] = stories("Earthquake strikes northern Japan, tsunami warning issued")
        watcher.check()
        self.assertFalse(watcher.take().bulletin)
        feeds.now["u"] = stories("Tsunami warning after strong earthquake strikes northern Japan")
        watcher.check()
        self.assertTrue(watcher.take().bulletin)
        feeds.now["w"] += stories("Japan earthquake: tsunami warning issued for northern coast")
        watcher.check()
        self.assertIsNone(watcher.take())  # already sent as a bulletin

    def test_breaking_is_a_bulletin_and_comes_first(self):
        feeds = Feeds()
        watcher = watcher_with(feeds)
        watcher.check()
        feeds.now["w"] = stories("Breaking: dam fails upstream of river city", "Museum opens new wing")
        watcher.check()
        self.assertTrue(watcher.take().bulletin)
        self.assertIsNone(watcher.take(bulletins_only=True))
        self.assertFalse(watcher.take().bulletin)

    def test_bulletins_can_be_turned_off(self):
        feeds = Feeds()
        watcher = watcher_with(feeds)
        watcher.detect_bulletins = False
        watcher.check()
        feeds.now["w"] = stories("Breaking: dam fails upstream of river city")
        watcher.check()
        self.assertFalse(watcher.take().bulletin)


class FakeWatcher:
    def __init__(self, items=()):
        self.items = list(items)
        self.dropped = False

    def start(self):
        pass

    def take(self, bulletins_only=False):
        for item in self.items:
            if item.bulletin or not bulletins_only:
                self.items.remove(item)
                return item
        return None

    def drop_waiting(self):
        self.dropped = True
        self.items = [i for i in self.items if i.bulletin]


class IdleModeTests(unittest.TestCase):
    def make(self, items=(), at=datetime(2026, 12, 5, 14, 30), **settings):
        config = copy.deepcopy(DEFAULTS)
        config["idle"].update(settings)
        self.clock = Clock()
        self.when = at
        self.link = FakeLink()
        self.tty = Teletype(self.link, partial(BaudotCodec), answerback="MUSEUM 1")
        return IdleMode(config, FakeWatcher(items), clock=self.clock, now=lambda: self.when)

    def out(self):
        return BaudotCodec().decode(bytes(self.link.sent))

    def item(self, title, bulletin=False):
        return WireItem("WORLD NEWS - BBC", Story(title, "WHAT HAPPENED."), bulletin)

    def test_waits_for_quiet_time(self):
        idle = self.make([self.item("HARBOR BRIDGE REOPENS")])
        self.assertFalse(idle.run(self.tty, last_input=self.clock.t - 60))
        self.assertTrue(idle.run(self.tty, last_input=self.clock.t - 11 * 60))
        out = self.out()
        self.assertIn("THE STATION IS ON THE WIRE. PRESS CAR RET FOR THE MENU.", out)
        self.assertIn("WORLD NEWS - BBC  SAT DEC 5 2026 2:30 PM\r\nHARBOR BRIDGE REOPENS", out)
        self.assertNotIn("\a", out)

    def test_bulletin_rings_five_times(self):
        idle = self.make([self.item("DAM FAILS UPSTREAM", bulletin=True)])
        idle.run(self.tty, last_input=0)
        self.assertIn("\a" * 5 + "BULLETIN  WORLD NEWS - BBC", self.out())

    def test_hourly_cap_spares_the_paper_but_not_bulletins(self):
        items = [self.item(f"STORY NUMBER {n}") for n in range(6)] + [self.item("BIG ONE", True)]
        idle = self.make(items, max_stories_per_hour=4)
        idle.run(self.tty, last_input=0)
        out = self.out()
        self.assertIn("BIG ONE", out)
        self.assertEqual(sum(f"STORY NUMBER {n}" in out for n in range(6)), 4)
        self.clock.t += 3601
        idle.run(self.tty, last_input=0)
        self.assertIn("STORY NUMBER 5", self.out())

    def test_quiet_hours_print_nothing_and_drop_the_backlog(self):
        idle = self.make([self.item("NIGHT STORY")], at=datetime(2026, 12, 5, 23, 15))
        self.assertFalse(idle.run(self.tty, last_input=0))
        self.assertTrue(idle.watcher.dropped)

    def test_time_check_on_the_hour_and_daily_line_test(self):
        idle = self.make(at=datetime(2026, 12, 5, 15, 2))
        idle.run(self.tty, last_input=0)
        idle.run(self.tty, last_input=0)
        out = self.out()
        self.assertEqual(out.count("TIME CHECK  SAT DEC 5 2026 3:02 PM"), 1)
        self.assertEqual(out.count("LINE TEST"), 1)
        self.assertIn("RYRYRY", out)
        self.assertIn("THE QUICK BROWN FOX JUMPED OVER THE LAZY DOG'S BACK 1234567890", out)
        self.assertIn("DE MUSEUM 1", out)
        self.when = datetime(2026, 12, 5, 15, 30)
        self.assertFalse(idle.run(self.tty, last_input=0))  # past the hour, test done today

    def test_line_test_waits_for_its_time(self):
        idle = self.make(at=datetime(2026, 12, 5, 8, 30), time_check=False)
        idle.run(self.tty, last_input=0)
        self.assertNotIn("LINE TEST", self.out())


def menu(config):
    from ttystation.programs import build_menu, load_programs
    programs = load_programs(config)
    return programs, build_menu(config, programs)


class StationIdleTests(unittest.TestCase):
    def run_station(self, typed, items, **tty_options):
        config = copy.deepcopy(DEFAULTS)
        config["idle"]["after_minutes"] = 0
        link = KeyboardLink(typed)
        keyboard = link.read

        def read(timeout):  # an empty entry: nothing typed for a while
            data = keyboard(timeout)
            if data == b"":
                time.sleep(timeout)
            return data
        link.read = read
        tty = Teletype(link, partial(BaudotCodec), **tty_options)
        idle = IdleMode(config, FakeWatcher(items), now=lambda: datetime(2026, 12, 5, 14, 30))
        original = tty.read_line

        def read_line(*args, **kwargs):
            if not link.lines:
                raise EOFError
            return original(*args, **kwargs)
        tty.read_line = read_line
        with mock.patch.object(IdleMode, "poll_seconds", lambda self: 0.05):
            with self.assertRaises(EOFError):
                Station(tty, config, *menu(config), idle=idle).run()
        return BaudotCodec().decode(bytes(link.sent))

    def test_prints_while_waiting_then_asks_again(self):
        out = self.run_station([b"", "X"], [WireItem("WORLD", Story("HARBOR BRIDGE REOPENS", ""), False)])
        self.assertIn("SELECTION: \r\n\r\nTHE STATION IS ON THE WIRE", out)
        self.assertIn("HARBOR BRIDGE REOPENS\r\n\r\nSELECTION: ", out)
        self.assertIn("NOT UNDERSTOOD", out)  # the visitor's X was read as usual

    def test_break_stops_the_wire_and_brings_the_menu(self):
        long_story = Story("LONG STORY", "WORDS " * 300)
        link_items = [WireItem("WORLD", long_story, False)]
        typed = [b""]
        with mock.patch("ttystation.terminal.BREAK_SETTLE", 0):
            config_tty = {"stop_on_break": True}
            out = self.run_break(typed, link_items, config_tty)
        self.assertIn("--- PRINTING STOPPED ---", out)
        self.assertGreater(out.count("TYPE A LETTER, THEN CAR RET."), 1)

    def run_break(self, typed, items, tty_options):
        link = KeyboardLink(typed)
        sent_at_break = []

        def break_received():
            if not sent_at_break and len(link.sent) > 600:
                sent_at_break.append(len(link.sent))
                return True
            return False
        link.break_received = break_received
        config = copy.deepcopy(DEFAULTS)
        config["idle"]["after_minutes"] = 0
        tty = Teletype(link, partial(BaudotCodec), **tty_options)
        idle = IdleMode(config, FakeWatcher(items), now=lambda: datetime(2026, 12, 5, 14, 30))
        original = tty.read_line

        def read_line(*args, **kwargs):
            if not link.lines and sent_at_break:
                raise EOFError
            return original(*args, **kwargs)
        tty.read_line = read_line
        with mock.patch.object(IdleMode, "poll_seconds", lambda self: 0.05):
            with self.assertRaises(EOFError):
                Station(tty, config, *menu(config), idle=idle).run()
        return BaudotCodec().decode(bytes(link.sent))


class QuietTimeoutTests(unittest.TestCase):
    def test_look_up_leaves_the_carriage_alone(self):
        link = FakeLink()
        tty = Teletype(link, partial(BaudotCodec))
        self.assertIsNone(tty.read_line("SELECTION: ", timeout=0.05, quiet_timeout=True))
        self.assertEqual(BaudotCodec().decode(bytes(link.sent)), "SELECTION: ")


if __name__ == "__main__":
    unittest.main()
