"""Idle mode: when no one is at the machine, the station goes on the wire.

After a few quiet minutes at the main menu the Teletype starts printing by
itself, the way a newsroom's wire printer did:

- new stories, as they appear on the news wires (a few an hour at most, to
  spare the paper);
- BULLETINS for big stories, announced with the bell as on the real wires
  (5 rings). A feed does not say how important a story is, so a story counts
  as big when two different wires carry it, or its headline says BREAKING;
- a time check on the hour;
- once a day, the line test operators ran from a tape loop: RYRYRY and the
  quick brown fox, then the station's identity.

Nothing prints during quiet hours (overnight by default). Typing anything,
or BREAK, brings the menu back.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from .programs.news import Story, fetch_feed, print_story
from .terminal import BREAK_STOP, RETURN_STOP, PrintStopped, Teletype
from .text import stamp

log = logging.getLogger(__name__)

BREAKING = re.compile(r"\bBREAKING\b|\bJUST IN\b", re.IGNORECASE)
# Words too common to say two headlines are about the same thing.
COMMON = set("""THE AND FOR WITH FROM THAT THIS WILL HAVE HAS HAD BEEN ARE WAS WERE
ITS INTO OVER AFTER ABOUT THAN THEY THEIR SAYS SAID NEW NEWS MORE MOST WHAT WHEN
WHO WHY HOW LIVE UPDATES YEAR YEARS FIRST LAST AMID""".split())
FOX = "THE QUICK BROWN FOX JUMPED OVER THE LAZY DOG'S BACK 1234567890"
LIVE_HINT = "THE STATION IS ON THE WIRE. PRESS CAR RET FOR THE MENU."
LIVE_HINT_BREAK = "THE STATION IS ON THE WIRE. BREAK STOPS IT; CAR RET BRINGS THE MENU."
KEEP_SECONDS = 12 * 3600  # how long headlines are remembered, for spotting the same story twice


def headline_words(title: str) -> set[str]:
    return {w for w in re.findall(r"[A-Z0-9']+", title.upper()) if len(w) >= 4 and w not in COMMON}


def same_story(a: str, b: str) -> bool:
    """Two headlines about the same event: most of the shorter one's
    significant words appear in the other."""
    wa, wb = headline_words(a), headline_words(b)
    if min(len(wa), len(wb)) < 3:
        return False
    return len(wa & wb) / min(len(wa), len(wb)) >= 0.6


@dataclass
class WireItem:
    wire: str
    story: Story
    bulletin: bool


class WireWatcher:
    """Reads the wires every few minutes in the background and queues the
    stories it has not seen before. The first reading of a wire only learns
    what is already there: idle mode prints news as it arrives, not old news."""

    def __init__(self, feeds: list[dict], timeout: float, user_agent: str, every_seconds: float,
                 fetch: Callable = fetch_feed, clock: Callable[[], float] = time.time):
        self.feeds = feeds
        self.timeout, self.user_agent = timeout, user_agent
        self.every = every_seconds
        self.fetch, self.clock = fetch, clock
        self.detect_bulletins = True
        self._lock = threading.Lock()
        self._queue: deque[WireItem] = deque()
        self._seen: dict[str, set[str]] = {}            # wire -> headlines seen
        self._recent: list[tuple[float, str, str]] = []  # (when, wire, headline), for "same story"
        self._bulletins: list[str] = []                  # headlines already sent as bulletins
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True, name="wire-watcher")
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            self.check()
            self._stop.wait(self.every)

    def check(self) -> None:
        """Read every wire once."""
        for feed in self.feeds:
            try:
                stories = self.fetch(feed["url"], self.timeout, self.user_agent)
            except Exception as exc:  # a wire being down is normal; try again next time
                log.info("idle: wire %s not read: %s", feed["name"], exc)
                continue
            self._take_in(feed["name"], stories)

    def _take_in(self, wire: str, stories: list[Story]) -> None:
        now = self.clock()
        with self._lock:
            self._recent = [r for r in self._recent if now - r[0] < KEEP_SECONDS]
            first_reading = wire not in self._seen
            seen = self._seen.setdefault(wire, set())
            for story in reversed(stories):  # feeds list the newest first
                if story.title in seen:
                    continue
                seen.add(story.title)
                others = [title for _, w, title in self._recent if w != wire]
                self._recent.append((now, wire, story.title))
                if first_reading:
                    continue
                if any(same_story(story.title, b) for b in self._bulletins):
                    continue  # already printed as a bulletin
                bulletin = self.detect_bulletins and (bool(BREAKING.search(story.title)) or any(
                    same_story(story.title, t) for t in others))
                if bulletin:
                    self._bulletins.append(story.title)
                    self._bulletins = self._bulletins[-50:]
                self._queue.append(WireItem(wire, story, bulletin))
            if len(seen) > 500:  # feeds keep ~50 items; forget the oldest names
                self._seen[wire] = set(list(seen)[-300:])

    def take(self, bulletins_only: bool = False) -> WireItem | None:
        """The next story to print: bulletins first."""
        with self._lock:
            for item in self._queue:
                if item.bulletin:
                    self._queue.remove(item)
                    return item
            if bulletins_only or not self._queue:
                return None
            return self._queue.popleft()

    def drop_waiting(self) -> None:
        """Forget queued ordinary stories (e.g. after hours of quiet time)."""
        with self._lock:
            self._queue = deque(item for item in self._queue if item.bulletin)


def parse_quiet_hours(text: str) -> tuple[int, int] | None:
    """'22:00-07:00' -> (1320, 420) in minutes after midnight; '' -> None."""
    found = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*", text or "")
    if not found:
        return None
    h1, m1, h2, m2 = map(int, found.groups())
    return h1 * 60 + m1, h2 * 60 + m2


def parse_time(text: str) -> int | None:
    found = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", text or "")
    return int(found[1]) * 60 + int(found[2]) if found else None


class IdleMode:
    """Decides what the station prints by itself while no one is using it."""

    def __init__(self, config: dict, watcher: WireWatcher | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 now: Callable[[], datetime] = datetime.now):
        s = self.settings = config["idle"]
        self.config = config
        self.clock, self.now = clock, now
        names = set(s.get("wires") or [])
        feeds = [f for f in config["news"].get("feeds", []) if not names or f["name"] in names]
        news = config["news"]
        self.watcher = watcher or WireWatcher(feeds, news["timeout"], news["user_agent"],
                                              s["check_minutes"] * 60)
        self.watcher.detect_bulletins = s["bulletins"]
        self.after = s["after_minutes"] * 60
        self.quiet = parse_quiet_hours(s["quiet_hours"])
        self.test_at = parse_time(s["line_test"])
        self.printed_times: deque[float] = deque()  # when ordinary stories printed, for the hourly cap
        self.last_hour_checked: tuple | None = None
        self.last_test_day = None
        self.live = False  # printed since the visitor left: the hint has been given

    def start(self) -> None:
        self.watcher.start()

    def poll_seconds(self) -> float:
        """How often the menu should look up from waiting for a key."""
        return 20.0

    def is_quiet_time(self, when: datetime) -> bool:
        if self.quiet is None:
            return False
        minute = when.hour * 60 + when.minute
        start, end = self.quiet
        return start <= minute < end if start <= end else minute >= start or minute < end

    def visitor_came(self) -> None:
        self.live = False

    def run(self, tty: Teletype, last_input: float) -> bool:
        """Print whatever is due. Returns True if anything was printed. A stop
        (BREAK, or CAR RET where BREAK cannot be seen) raises PrintStopped."""
        if self.clock() - last_input < self.after:
            return False
        when = self.now()
        if self.is_quiet_time(when):
            self.watcher.drop_waiting()  # the morning should not start with a night's backlog
            return False
        printed = False
        with tty.stop_on_return() if not tty.stop_on_break else nullcontext():
            if self.settings["line_test"] and self.test_due(when):
                self.start_printing(tty, printed)
                self.line_test(tty)
                printed = True
            if self.settings["time_check"] and self.time_check_due(when):
                self.start_printing(tty, printed)
                tty.line(f"TIME CHECK  {stamp(when)}")
                tty.newline()
                printed = True
            while True:
                item = self.watcher.take(bulletins_only=not self.room_for_story())
                if item is None:
                    break
                self.start_printing(tty, printed)
                self.print_item(tty, item, when)
                printed = True
        if printed:
            tty.quiet_codes = 0  # nobody is waiting: no "your turn" bell at the prompt
        return printed

    def start_printing(self, tty: Teletype, already: bool) -> None:
        if already:
            return
        tty.start_line()
        tty.newline()
        if not self.live:
            tty.paragraph(LIVE_HINT_BREAK if tty.stop_on_break else LIVE_HINT)
            tty.newline()
            self.live = True

    def room_for_story(self) -> bool:
        cutoff = self.clock() - 3600
        while self.printed_times and self.printed_times[0] < cutoff:
            self.printed_times.popleft()
        return len(self.printed_times) < self.settings["max_stories_per_hour"]

    def time_check_due(self, when: datetime) -> bool:
        key = (when.date(), when.hour)
        if when.minute >= 10 or key == self.last_hour_checked:
            return False
        self.last_hour_checked = key
        return True

    def test_due(self, when: datetime) -> bool:
        if self.test_at is None or self.last_test_day == when.date():
            return False
        if when.hour * 60 + when.minute < self.test_at:
            return False
        self.last_test_day = when.date()
        return True

    def line_test(self, tty: Teletype) -> None:
        """The daily line test, as sent from a test tape."""
        tty.line("LINE TEST")
        tty.line(("RY" * tty.width)[: tty.width])
        tty.line(FOX)
        ident = tty.answerback or self.config["station"]["name"]
        tty.line(f"DE {ident}  {stamp(self.now())}")  # DE: "from", in telegraph usage
        tty.newline()

    def print_item(self, tty: Teletype, item: WireItem, when: datetime) -> None:
        if item.bulletin:
            tty.ring("bulletin")
            tty.line(f"BULLETIN  {item.wire}  {stamp(when)}")
        else:
            self.printed_times.append(self.clock())
            tty.line(f"{item.wire}  {stamp(when)}")
        print_story(tty, item.story, self.config["news"]["max_summary_chars"])


def stopped_by_visitor(stop: PrintStopped) -> bool:
    return stop.reason in (BREAK_STOP, RETURN_STOP)
