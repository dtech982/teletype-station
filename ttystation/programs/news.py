"""News from RSS or Atom feeds, printed like wire copy.

The machine prints the latest stories in full, one after another, the way a
wire printer did; left alone it makes a good display. BREAK interrupts the
broadcast and returns to the menu, as BREAK interrupted a sending station.
Where BREAK cannot be detected (see the calibration's BREAK step), CAR RET
stops it instead. Each download is kept
on disk, so when the internet is down the visitor still gets the last news
received, marked with the time it arrived.
"""

from __future__ import annotations

import json
import logging
import re
from contextlib import nullcontext
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

from ..net import fetch
from ..terminal import BREAK_STOP, RETURN_STOP, PrintStopped, Teletype
from ..text import clean_html, stamp, trim
from .base import Program

log = logging.getLogger(__name__)

# Letters for choosing a wire. Letters, not digits: digits need the FIGS key,
# which visitors will not know to press.
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
STOP_HINT = "PRESS BREAK TO STOP THE NEWS AND RETURN TO THE MENU."
RETURN_HINT = "PRESS CAR RET TO STOP THE NEWS AND RETURN TO THE MENU."  # BREAK not detected


@dataclass
class Story:
    title: str
    summary: str


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_feed(data: bytes) -> list[Story]:
    """Read stories from RSS 2.0, RSS 1.0 or Atom."""
    root = ET.fromstring(data)
    stories = []
    for el in root.iter():
        if _local(el.tag) not in ("item", "entry"):
            continue
        fields: dict[str, str] = {}
        for child in el:
            fields.setdefault(_local(child.tag), child.text or "")
        title = clean_html(fields.get("title", ""))
        summary = clean_html(fields.get("description") or fields.get("summary") or fields.get("content") or "")
        if title:
            stories.append(Story(title, summary))
    return stories


def fetch_feed(url: str, timeout: float, user_agent: str, check=None) -> list[Story]:
    return parse_feed(fetch(url, timeout, user_agent, check=check))


def print_story(tty: Teletype, story: Story, max_summary_chars: int) -> None:
    """A story as wire copy: the headline, then the summary indented."""
    tty.paragraph(story.title)
    if story.summary and story.summary != story.title:
        tty.paragraph(trim(story.summary, max_summary_chars), indent="  ")
    tty.newline()


# Saved copies ----------------------------------------------------------

def cache_file(cache_dir: str | Path, url: str) -> Path:
    slug = re.sub(r"[^a-z0-9]+", "-", url.lower().split("://", 1)[-1]).strip("-")[:80]
    return Path(cache_dir) / f"news-{slug}.json"


def save_stories(path: Path, url: str, stories: list[Story], received: datetime) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"url": url, "received": received.isoformat(timespec="seconds"),
                                   "stories": [asdict(s) for s in stories]}))
        tmp.replace(path)  # never leave a half-written file
    except OSError as exc:
        log.warning("could not save news to %s: %s", path, exc)


def load_stories(path: Path, max_age: timedelta, now: datetime) -> tuple[list[Story], datetime] | None:
    """The saved stories and when they arrived, or None if missing or too old."""
    try:
        data = json.loads(path.read_text())
        received = datetime.fromisoformat(data["received"])
        stories = [Story(s["title"], s["summary"]) for s in data["stories"]]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if now - received > max_age or not stories:
        return None
    return stories, received


class NewsProgram(Program):
    key = "N"
    title = "LATEST NEWS"

    def run(self, tty: Teletype) -> None:
        feed = self.choose_feed(tty)
        if feed is None:
            return
        got = self.get_stories(tty, feed)
        if got is None:
            return
        stories, received = got
        tty.newline()
        tty.line(f"{feed['name']}  {stamp(received)}")
        tty.paragraph(STOP_HINT if tty.stop_on_break else RETURN_HINT)
        tty.newline()
        try:
            with tty.stop_on_return() if not tty.stop_on_break else nullcontext():
                for story in stories[: self.settings["stories"]]:
                    self.story(tty, story)
                tty.line("- 30 -")
        except PrintStopped as stop:
            if stop.reason not in (BREAK_STOP, RETURN_STOP):
                raise  # Ctrl+C, the photo page...: the station handles those
            tty.recover("--- NEWS STOPPED ---")
        tty.tear()

    def choose_feed(self, tty: Teletype) -> dict | None:
        feeds = self.settings.get("feeds", [])
        if not feeds:
            tty.line("NO NEWS WIRES ARE SET UP.")
            return None
        if len(feeds) == 1:
            return feeds[0]
        letters = LETTERS[: len(feeds)]
        tty.line("CHOOSE A WIRE:")
        for letter, f in zip(letters, feeds):
            tty.line(f"  {letter}  {f['name']}")
        answer = tty.read_line("WIRE: ", timeout=self.settings["idle_timeout"]) or ""
        if not answer or answer[0] not in letters:
            tty.line("NO SUCH WIRE.")
            return None
        return feeds[letters.index(answer[0])]

    def get_stories(self, tty: Teletype, feed: dict) -> tuple[list[Story], datetime] | None:
        """Fresh stories, or the saved copy if the wire is down."""
        s = self.settings
        path = cache_file(self.config["station"].get("cache_dir", "cache"), feed["url"])
        tty.line(f"CONNECTING TO {feed['name']}...")
        try:
            stories = fetch_feed(feed["url"], s["timeout"], s["user_agent"], check=tty.check_stop)
        except PrintStopped:
            raise
        except Exception as exc:
            log.warning("news feed failed: %s", exc)
            saved = load_stories(path, timedelta(hours=s["saved_hours"]), datetime.now())
            if saved is None:
                tty.line("THE WIRE IS DOWN. PLEASE TRY AGAIN LATER.")
                return None
            tty.line("THE WIRE IS DOWN. HERE IS THE LAST NEWS RECEIVED.")
            return saved
        if not stories:
            tty.line("NO NEWS ON THE WIRE.")
            return None
        now = datetime.now()
        save_stories(path, feed["url"], stories, now)
        return stories, now

    def story(self, tty: Teletype, story: Story) -> None:
        print_story(tty, story, self.settings["max_summary_chars"])
