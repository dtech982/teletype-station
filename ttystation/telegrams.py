"""Telegrams at this station: those its visitors write, and those sent to it
from the web page by its telex number.

A web telegram arrives with the station's telexes (see telex.Mailroom) and is
typed on the telegram blank (telegram_form.py). With [telegram] hold on, it
waits instead, in a small file only the computer's user can read, until the
operator prints or declines it (SETTINGS, TELEX, G).
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

from .telegram_form import Numbers, Telegram, render, sheet_size, tear_line, telegram_body
from .terminal import Teletype

log = logging.getLogger(__name__)

NUMBERS_FILE = "telegram-number.txt"
HELD_FILE = "telegram-held.json"
MAX_HELD = 100
HELD_DAYS = 30


def web_access(config: dict) -> str:
    """Who may send this station telegrams from the web page: off, code or
    open. Only a station on the telex network can take them at all."""
    from .exchange import telegram_access
    telex = config.get("telex") or {}
    if not (telex.get("enabled") and telex.get("number") and telex.get("key")):
        return "off"
    return telegram_access((config.get("telegram") or {}).get("web", "off"))


def page_url(config: dict) -> str:
    """The telegram page, as a visitor types it: TELETYPE-STATION.VERCEL.APP/TELEGRAM."""
    return short_url_for(config, "/telegram")


def station_place(config: dict) -> str:
    telex = config.get("telex") or {}
    weather = config.get("weather") or {}
    return telex.get("place") or weather.get("place") or ""


def telex_number(config: dict) -> str:
    telex = config.get("telex") or {}
    if not (telex.get("enabled") and telex.get("number")):
        return ""
    from .telex import show_number
    return show_number(str(telex["number"]))


def next_number(config: dict) -> str:
    cache = config["station"].get("cache_dir")
    if not cache:
        return ""
    return Numbers(Path(cache) / NUMBERS_FILE).next(config["station"]["name"])


def telegram_lines(tty: Teletype, config: dict, telegram: Telegram, origin: str = "",
                   style: str | None = None) -> list[str]:
    """The telegram on this station's blank, as lines to type."""
    style = style or (config.get("telegram") or {}).get("style", "classic")
    return render(telegram, style, tty.width, config["station"]["name"],
                  place=station_place(config), telex_number=telex_number(config),
                  charset=tty.charset, origin=origin)


def delivery_slip(config: dict, code: str, width: int) -> list[str]:
    """Typed under a shared telegram: where to read it, and its delivery code."""
    import textwrap
    url = short_url_for(config, "/t")
    shown = f"{code[:4]}-{code[4:]}"
    return ["", "-" * min(width, 40)] + textwrap.wrap(
        f"TO READ THIS TELEGRAM ON A PHONE, SHARE IT, OR ANSWER IT: GO TO {url}", width) + \
        [f"DELIVERY CODE  {shown}"]


def short_url_for(config: dict, path: str) -> str:
    from .programs.photo import short_url
    from .telex import exchange_url
    return short_url(exchange_url(config) + path)


def type_telegram(tty: Teletype, config: dict, telegram: Telegram, origin: str = "",
                  style: str | None = None, lines: list[str] | None = None,
                  slip: list[str] | None = None) -> None:
    """Type a telegram on this station's blank (lines: already rendered), with
    a delivery slip under it if it was shared, between tear lines."""
    if lines is None:
        lines = telegram_lines(tty, config, telegram, origin, style)
    settings = config.get("telegram") or {}
    lines = [""] + lines + (slip or [])  # a margin under the top edge
    size = sheet_size(len(lines), settings.get("sheet", "auto"),
                      int(settings.get("sheet_lines", 66))) if tty.tear_lines else 0
    tty.start_line()
    tty.newline()
    if size:
        tty.line(tear_line(tty.width))
    for line in lines:
        tty.line(line.rstrip())
    if size:
        tty.newline(size - 1 - len(lines))
        tty.line(tear_line(tty.width))
        tty.newline(int(settings.get("feed_lines", 6)))  # up past the tear bar


def web_telegram(item: dict, config: dict) -> Telegram:
    """A telegram from the web page, ready to type."""
    sent = datetime.fromtimestamp(item["sent"]) if item.get("sent") else datetime.now()
    return Telegram(to=item.get("to_name", ""), body=telegram_body(item["text"]),
                    sender=item.get("sender", ""), number=next_number(config), filed=sent)


def print_web_telegram(tty: Teletype, item: dict, config: dict) -> None:
    tty.ring("received")
    reply_to = item.get("reply_to")
    type_telegram(tty, config, web_telegram(item, config),
                  origin=f"WEB REPLY TO {reply_to}" if reply_to else "WEB")
    tty.ring("done")


class Held:
    """Web telegrams waiting for the operator, oldest first."""

    def __init__(self, path: Path, clock: Callable[[], float] = time.time):
        self.path = path
        self.clock = clock

    @classmethod
    def for_config(cls, config: dict) -> Held:
        return cls(Path(config["station"]["cache_dir"]) / HELD_FILE)

    def items(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return []
        from .telex import checked_item
        out = []
        for raw in data if isinstance(data, list) else []:
            item = checked_item(raw)
            held = raw.get("held") if isinstance(raw, dict) else None
            if item and item["type"] == "telegram" and isinstance(held, (int, float)) and \
                    self.clock() - held < HELD_DAYS * 86400:
                out.append({**item, "held": held})
        return out

    def _save(self, items: list[dict]) -> None:
        try:
            if not items:
                self.path.unlink(missing_ok=True)
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(items[-MAX_HELD:]))
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except OSError as exc:
            log.warning("could not save held telegrams: %s", exc)

    def add(self, item: dict) -> None:
        self._save(self.items() + [{**item, "held": self.clock()}])

    def remove(self, ref: str) -> None:
        self._save([i for i in self.items() if i.get("ref") != ref])
