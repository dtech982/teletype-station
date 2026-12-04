"""News from RSS or Atom feeds, printed like wire copy.

By default the machine prints a page of lettered headlines; the visitor types
a letter to read that story. Each download is kept on disk, so when the
internet is down the visitor still gets the last news received, marked with
the time it arrived.
"""

from __future__ import annotations

import json
import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

from ..net import fetch
from ..terminal import PrintStopped, Teletype
from ..text import clean_html, stamp, trim
from .base import Program

log = logging.getLogger(__name__)

# Story letters. M is kept free for "more headlines". Letters, not digits:
# digits need the FIGS key, which visitors will not know to press.
LETTERS = "ABCDEFGHIJKL"
MORE = "M"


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
        stories = stories[: self.settings["max_items"]]
        tty.newline()
        tty.line(f"{feed['name']}  {stamp(received)}")
        tty.newline()
        if self.settings["headlines_first"]:
            self.headlines(tty, stories)
        else:
            self.pages(tty, stories)
        tty.line("- 30 -")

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

    # Headlines first --------------------------------------------------

    def headlines(self, tty: Teletype, stories: list[Story]) -> None:
        stories = stories[: len(LETTERS)]
        per_page = max(1, self.settings["headlines_per_page"])
        shown = 0

        def show_more() -> None:
            nonlocal shown
            end = min(shown + per_page, len(stories))
            for i in range(shown, end):
                tty.paragraph(stories[i].title, indent=f"{LETTERS[i]}  ", subsequent_indent="   ")
            shown = end

        show_more()
        tty.newline()
        more = f" {MORE} FOR MORE HEADLINES." if shown < len(stories) else ""
        tty.paragraph(f"TYPE A LETTER TO READ THAT STORY.{more} CAR RET. ALONE TO FINISH.")
        while True:
            answer = tty.read_line("STORY: ", timeout=self.settings["idle_timeout"])
            if not answer:
                return
            choice = answer[0]
            if choice == MORE and shown < len(stories):
                tty.newline()
                show_more()
                tty.newline()
            elif choice in LETTERS[:shown]:
                tty.newline()
                self.story(tty, stories[LETTERS.index(choice)], full=True)
            else:
                tty.paragraph(f"TYPE A LETTER FROM A TO {LETTERS[shown - 1]}"
                         + (f", {MORE}" if shown < len(stories) else "") + ", OR JUST CAR RET.")

    def story(self, tty: Teletype, story: Story, full: bool = False) -> None:
        s = self.settings
        tty.paragraph(story.title)
        if (s["show_summary"] or full) and story.summary and story.summary != story.title:
            tty.paragraph(trim(story.summary, s["max_summary_chars"]), indent="  ")
        elif full:
            tty.line("  NO MORE DETAIL ON THE WIRE.")
        tty.newline()

    # Every story in full, a page at a time (headlines_first = false) --

    def pages(self, tty: Teletype, stories: list[Story]) -> None:
        per_page = max(1, self.settings["items_per_page"])
        for i, story in enumerate(stories, start=1):
            self.story(tty, story)
            if i % per_page == 0 and i < len(stories):
                answer = tty.read_line("MORE NEWS? Y OR N: ", timeout=self.settings["idle_timeout"]) or ""
                tty.newline()
                if not answer.startswith("Y"):
                    break
