"""News from RSS or Atom feeds, printed like wire copy."""

from __future__ import annotations

import logging
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from ..terminal import Teletype
from ..text import clean_html, stamp, trim
from .base import Program

log = logging.getLogger(__name__)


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


def fetch_feed(url: str, timeout: float, user_agent: str) -> list[Story]:
    request = urllib.request.Request(url, headers={"User-Agent": user_agent})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return parse_feed(response.read())


class NewsProgram(Program):
    key = "N"
    title = "LATEST NEWS"

    def run(self, tty: Teletype) -> None:
        s = self.settings
        feeds = s.get("feeds", [])
        if not feeds:
            tty.line("NO NEWS WIRES ARE SET UP.")
            return

        feed = feeds[0]
        if len(feeds) > 1:
            letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
            tty.line("CHOOSE A WIRE:")
            for letter, f in zip(letters, feeds):
                tty.line(f"  {letter}  {f['name']}")
            answer = tty.read_line("WIRE: ") or ""
            if not answer or answer[0] not in letters[: len(feeds)]:
                tty.line("NO SUCH WIRE.")
                return
            feed = feeds[letters.index(answer[0])]

        tty.line(f"CONNECTING TO {feed['name']}...")
        try:
            stories = fetch_feed(feed["url"], s["timeout"], s["user_agent"])
        except Exception:
            log.exception("news feed failed: %s", feed["url"])
            tty.line("THE WIRE IS DOWN. PLEASE TRY AGAIN LATER.")
            return
        if not stories:
            tty.line("NO NEWS ON THE WIRE.")
            return

        stories = stories[: s["max_items"]]
        tty.newline()
        tty.line(f"{feed['name']}  {stamp()}")
        tty.newline()
        per_page = max(1, s["items_per_page"])
        for i, story in enumerate(stories, start=1):
            tty.paragraph(story.title)
            if s["show_summary"] and story.summary and story.summary != story.title:
                tty.paragraph(trim(story.summary, s["max_summary_chars"]), indent="  ")
            tty.newline()
            if i % per_page == 0 and i < len(stories):
                answer = tty.read_line("MORE NEWS? Y OR N: ") or ""
                tty.newline()
                if not answer.startswith("Y"):
                    break
        tty.line("- 30 -")
