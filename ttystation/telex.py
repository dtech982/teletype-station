"""This station on the telex network: its number, its directory, and printing
the telexes that arrive.

Telexes print in the form teleprinter networks used: ZCZC and the message
number open one, NNNN closes it. The bell rings as one arrives. When the far
station has printed a telex this station sent, a delivery note prints here.

    ttystation telex join             # get a telex number (once)
    ttystation telex status
    ttystation telex enquiry MUSEUM   # look up listed stations
    ttystation telex directory        # this station's own directory
    ttystation telex note 9104271 "AUNT RUTH"

See exchange.py for the other end, and programs/telex.py for the menu.
"""

from __future__ import annotations

import json
import logging
import secrets
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Callable

from .exchange import (AREAS, MAX_ANSWERBACK, clean_message, clean_text, default_answerback,
                       normal_number, telegram_access)
from .terminal import PrintStopped, Teletype
from .text import stamp

log = logging.getLogger(__name__)

SIGNALS = {
    "NP": "NO SUCH NUMBER.",
    "NA": "THAT STATION DOES NOT ACCEPT TELEXES FROM THIS ONE.",
}


class TelexError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def exchange_url(config: dict) -> str:
    return (config["telex"]["url"] or config["relay"]["url"]).rstrip("/")


def show_number(number: str) -> str:
    """'9104271' -> '910 4271'"""
    return f"{number[:3]} {number[3:]}" if len(number) == 7 else number


class TelexClient:
    """Talks to the exchange as one station."""

    def __init__(self, url: str, number: str = "", key: str = "", timeout: float = 8.0):
        self.url = url.rstrip("/")
        self.number = normal_number(number) or ""
        self.key = key.strip()
        self.timeout = timeout
        self.answerback = ""

    @classmethod
    def from_config(cls, config: dict) -> TelexClient | None:
        t = config["telex"]
        if not (t["enabled"] and normal_number(t["number"]) and t["key"]):
            return None
        client = cls(exchange_url(config), t["number"], t["key"])
        client.answerback = t["answerback"]
        return client

    def call(self, payload: dict, token: str | None = None) -> dict:
        headers = {"Content-Type": "application/json", "User-Agent": "ttystation"}
        if self.number:
            headers["X-Telex-Number"] = self.number
        if token or self.key:
            headers["Authorization"] = f"Bearer {token or self.key}"
        request = urllib.request.Request(f"{self.url}/api/telex", data=json.dumps(payload).encode(),
                                         method="POST", headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            try:
                message = json.load(exc).get("error", "")
            except Exception:
                message = ""
            raise TelexError(message or f"the exchange answered {exc.code}", exc.code) from None
        except (OSError, ValueError) as exc:
            raise TelexError(f"the exchange could not be reached ({exc})") from None

    def join(self, area: str, profile: dict) -> dict:
        """Get a number. Returns the new station's record, with its secret key."""
        key = secrets.token_urlsafe(24)
        record = self.call({"action": "join", "area": area, "key": key, **profile})
        self.number, self.key, self.answerback = record["number"], key, record["answerback"]
        return {**record, "key": key}

    def whoami(self) -> dict:
        return self.call({"action": "whoami"})

    def profile(self, settings: dict) -> dict:
        record = self.call({"action": "profile", **settings})
        self.answerback = record["answerback"]
        return record

    def dial(self, number: str) -> dict:
        return self.call({"action": "dial", "number": number})

    def enquiry(self, query: str) -> list[dict]:
        return self.call({"action": "enquiry", "query": query})["stations"]

    def status(self, numbers: list[str]) -> dict:
        return self.call({"action": "status", "numbers": numbers})["stations"] if numbers else {}

    def send(self, to: str, text: str) -> dict:
        return self.call({"action": "send", "to": to, "text": text})

    def inbox(self, after: int, absent: bool = False) -> dict:
        return self.call({"action": "inbox", "after": after, "absent": absent})

    def delivered(self, number: int, receipt: bool = True, state: str | None = None) -> None:
        payload = {"action": "delivered", "number": number, "receipt": receipt}
        if state:
            payload["state"] = state  # a web telegram: printed, held or declined
        self.call(payload)

    def telegram_code(self) -> dict:
        """A code for the Teletype to print: one telegram from the web page."""
        return self.call({"action": "telegram_code"})

    def share(self, lines: list[str], telegram: dict) -> dict:
        """Keep a telegram typed here at the exchange, to be read with a
        delivery code: {"code", "days"}."""
        return self.call({"action": "telegram_share", "lines": lines, **telegram})

    def telegram_report(self, ref: str, state: str) -> None:
        """A held web telegram was printed or declined here."""
        self.call({"action": "telegram_report", "ref": ref, "state": state})

    def leave(self) -> dict:
        """Take this station off the network for good; its number is retired."""
        return self.call({"action": "leave"})

    def remove(self, number: str, owner_token: str) -> dict:
        """The exchange's owner only (EXCHANGE_OWNER_TOKEN): take any station off."""
        return self.call({"action": "remove", "number": number}, token=owner_token)


def profile_settings(config: dict) -> dict:
    """What the exchange needs to know of this station's [telex] settings."""
    t = config["telex"]
    g = config.get("telegram") or {}
    return {"name": t["name"] or config["station"]["name"],
            "place": t["place"] or config["weather"]["place"],
            "answerback": t["answerback"], "listed": t["listed"], "accept": t["accept"],
            "approved": t["approved"], "block": t["block"],
            "telegrams": telegram_access(g.get("web", "off")), "filter": bool(g.get("filter", True)),
            "filter_words": list(g.get("filter_words") or [])}


class Directory:
    """This station's own telex directory: the stations it has written to or
    heard from, each with the answerback last seen and, if the operator
    wrote one, a note. Notes stay here; the exchange never sees them."""

    def __init__(self, path: Path, clock: Callable[[], float] = time.time):
        self.path = path
        self.clock = clock
        self._lock = threading.Lock()
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            data = {}
        self.entries: dict[str, dict] = {}
        for number, entry in (data.items() if isinstance(data, dict) else []):
            if normal_number(number) == number and isinstance(entry, dict):
                last = entry.get("last")
                self.entries[number] = {
                    "answerback": clean_text(entry.get("answerback"), MAX_ANSWERBACK),
                    "note": clean_text(entry.get("note"), 30),
                    "last": last if isinstance(last, (int, float)) and not isinstance(last, bool) else 0}

    @classmethod
    def for_config(cls, config: dict) -> Directory:
        return cls(Path(config["telex"]["directory_file"]))

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.entries, indent=1))
        except OSError as exc:
            log.warning("could not save the telex directory: %s", exc)

    def met(self, number: str, answerback: str) -> None:
        """Written to, or heard from, just now."""
        with self._lock:
            entry = self.entries.setdefault(number, {"note": ""})
            entry["answerback"] = answerback or entry.get("answerback", "")
            entry["last"] = self.clock()
            self._save()

    def note(self, number: str, note: str) -> bool:
        with self._lock:
            if number not in self.entries:
                return False
            self.entries[number]["note"] = note
            self._save()
            return True

    def remove(self, number: str) -> bool:
        with self._lock:
            found = self.entries.pop(number, None) is not None
            if found:
                self._save()
            return found

    def update(self, current: dict) -> None:
        """Answerbacks as the exchange has them now (stations change them)."""
        with self._lock:
            for number, info in current.items():
                if number in self.entries:
                    self.entries[number]["answerback"] = info["answerback"]
            self._save()

    def listing(self) -> list[tuple[str, dict]]:
        """Most recent contact first."""
        with self._lock:
            return sorted(self.entries.items(), key=lambda kv: -kv[1].get("last", 0))


def item_time(when: object) -> float | None:
    return when if isinstance(when, (int, float)) and not isinstance(when, bool) and \
        0 < when < 1e10 else None


def checked_item(item: object) -> dict | None:
    """An item from the exchange, as this station will print it: every field
    checked and cleaned, so whatever answers at the exchange's address can
    print only letters and figures (no bells, no line codes), and a malformed
    item is dropped rather than stopping the station. None: drop it."""
    if not isinstance(item, dict):
        return None
    number = item.get("number")
    if not isinstance(number, int) or isinstance(number, bool) or number < 1:
        return None
    when = item.get("sent") if item.get("type") == "message" else item.get("printed")
    when = when if isinstance(when, (int, float)) and not isinstance(when, bool) and \
        0 < when < 1e10 else None
    if item.get("type") == "message":
        sender, to = normal_number(item.get("from")), normal_number(item.get("to"))
        text = clean_message(item.get("text"))
        if not (sender and to and text):
            return None
        return {"type": "message", "number": number, "from": sender, "to": to, "text": text,
                "from_answerback": clean_text(item.get("from_answerback"), MAX_ANSWERBACK),
                "to_answerback": clean_text(item.get("to_answerback"), MAX_ANSWERBACK),
                "sent": when}
    if item.get("type") == "telegram":  # from the web page
        to, ref = normal_number(item.get("to")), item.get("ref")
        text = clean_text(item.get("text"), 1000)
        if not (to and text and isinstance(ref, str) and ref.isalnum() and len(ref) == 8):
            return None
        return {"type": "telegram", "number": number, "to": to, "ref": ref.upper(), "text": text,
                "to_name": clean_text(item.get("to_name"), 40),
                "sender": clean_text(item.get("sender"), 40), "sent": item_time(item.get("sent")),
                **({"reply_to": clean_text(item["reply_to"], 16)}
                   if isinstance(item.get("reply_to"), str) and item["reply_to"].strip() else {})}
    if item.get("type") == "receipt":
        to, about = normal_number(item.get("to")), item.get("about")
        if not to or not isinstance(about, int) or isinstance(about, bool) or not 0 < about < 10**9:
            return None
        return {"type": "receipt", "number": number, "to": to, "about": about,
                "to_answerback": clean_text(item.get("to_answerback"), MAX_ANSWERBACK),
                "printed": when}
    return None


def telex_header(item: dict, mine: str) -> list[str]:
    """The lines a telex opens with, as the receiving machine prints them."""
    sent = datetime.fromtimestamp(item["sent"]) if item.get("sent") else datetime.now()
    return [f"ZCZC {item['number']:04d}  {stamp(sent)}",
            f"FROM {show_number(item['from'])}  {item.get('from_answerback', '')}".rstrip(),
            f"TO   {show_number(item['to'])}  {item.get('to_answerback') or mine}".rstrip()]


def print_telex(tty: Teletype, item: dict, mine: str, copy_printed: float | None = None) -> None:
    """A telex as the receiving machine prints it. copy_printed: this is a
    reprint of one first printed then."""
    for line in telex_header(item, mine):
        tty.line(line)
    if copy_printed:
        tty.line(f"COPY. FIRST PRINTED HERE {stamp(datetime.fromtimestamp(copy_printed))}")
    tty.newline()
    for line in item["text"].split("\n"):
        if line:
            tty.paragraph(line)
        else:
            tty.newline()
    tty.newline()
    tty.line("NNNN")
    tty.tear()


class Received:
    """Copies of the telexes this station has printed, so the operator can
    print one again: the last telex.keep of them, none older than
    telex.keep_days (both read afresh, so a change applies at once). Kept
    only on this computer, readable by its user alone. keep = 0: no copies."""

    def __init__(self, path: Path, config: dict, clock: Callable[[], float] = time.time):
        self.path = path
        self.config = config
        self.clock = clock
        self._lock = threading.Lock()
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            data = []
        self.copies: list[dict] = []
        for entry in data if isinstance(data, list) else []:
            item = checked_item(entry) if isinstance(entry, dict) else None
            printed = entry.get("printed_here") if isinstance(entry, dict) else None
            if item and item["type"] == "message" and isinstance(printed, (int, float)) \
                    and not isinstance(printed, bool):
                self.copies.append({**item, "printed_here": float(printed)})
        self._prune()

    @classmethod
    def for_config(cls, config: dict) -> Received:
        return cls(Path(config["telex"]["received_file"]), config)

    def _limits(self) -> tuple[int, float]:
        t = self.config["telex"]
        keep = max(0, min(200, int(t.get("keep", 20))))
        days = max(1, min(365, int(t.get("keep_days", 30))))
        return keep, days * 86400.0

    def _prune(self) -> bool:
        keep, age = self._limits()
        oldest = self.clock() - age
        kept = [c for c in self.copies if c["printed_here"] >= oldest]
        kept = kept[-keep:] if keep else []
        changed = len(kept) != len(self.copies)
        self.copies = kept
        return changed

    def _save(self) -> None:
        import os
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if not self.copies:
                self.path.unlink(missing_ok=True)
                return
            temporary = self.path.with_name(self.path.name + ".new")
            temporary.write_text(json.dumps(self.copies, indent=1))
            os.chmod(temporary, 0o600)
            os.replace(temporary, self.path)
        except OSError as exc:
            log.warning("could not save the copies of received telexes: %s", exc)

    def add(self, item: dict) -> None:
        """A telex has just printed here."""
        with self._lock:
            if self._limits()[0] == 0:
                if self.copies:
                    self.copies = []
                    self._save()
                return
            self.copies.append({**item, "printed_here": self.clock()})
            self._prune()
            self._save()

    def items(self) -> list[dict]:
        """The copies kept, newest first."""
        with self._lock:
            if self._prune():
                self._save()
            return list(reversed(self.copies))

    def clear(self) -> None:
        with self._lock:
            self.copies = []
            self._save()


PAGE = 50  # at most this many items are taken from one answer


class Mailroom:
    """Fetches this station's telexes in the background; the station's menu
    prints them (see run) when the machine is free."""

    def __init__(self, config: dict, client: TelexClient, directory: Directory | None = None,
                 state_file: Path | None = None, now: Callable[[], datetime] = datetime.now,
                 received: Received | None = None, held=None):
        self.config = config
        self.held = held  # web telegrams waiting for the operator (telegrams.Held)
        self.client = client
        self.directory = directory
        self.received = received  # copies kept for reprinting
        self.every = config["telex"]["poll_seconds"]
        self.reload()
        self.state_file = state_file or Path(config["station"]["cache_dir"]) / "telex-state.json"
        self.now = now
        self._lock = threading.Lock()
        self._queue: deque[dict] = deque()
        self._queued: set[int] = set()
        self._after = self._load_after()   # highest message number fetched
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._profile_sent = False
        self.problem = ""
        self.last_sender: tuple[str, str] | None = None  # (number, answerback), for BLOCK LAST SENDER

    def reload(self) -> None:
        """Take up changed [telex] settings, and send them to the exchange
        at the next check."""
        from .idle import parse_quiet_hours  # (idle imports the programs, which import this)
        from .wordfilter import from_settings
        t = self.config["telex"]
        self.quiet = parse_quiet_hours(t["quiet_hours"])
        self.filter = from_settings(self.config.get("telegram"))
        self.block = {n for n in (normal_number(b) for b in t["block"]) if n}
        self._profile_sent = False

    # Bookkeeping: the last message number handled survives a restart, so a
    # station picks up where it left off (printed telexes are gone anyway).

    def _load_after(self) -> int:
        try:
            data = json.loads(self.state_file.read_text())
            if data.get("number") == self.client.number:
                return int(data.get("after", 0))
        except (OSError, ValueError, TypeError):
            pass
        return 0

    def _save_after(self) -> None:
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            self.state_file.write_text(json.dumps({"number": self.client.number, "after": self._after}))
        except OSError as exc:
            log.warning("could not save telex state: %s", exc)

    # Fetching

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True, name="telex")
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            self.fetch()
            self._stop.wait(self.every)

    def fetch(self) -> None:
        try:
            if not self._profile_sent:  # config.toml is where the settings live
                self.client.profile(profile_settings(self.config))
                self._profile_sent = True
            absent = self.is_quiet_time(self.now())
            for _ in range(20):  # catch up a backlog, a page at a time
                reply = self.client.inbox(self._after, absent)
                latest = reply.get("latest") if isinstance(reply, dict) else None
                raw = reply.get("items") if isinstance(reply, dict) else None
                if not isinstance(latest, int) or not isinstance(raw, list):
                    raise TelexError("the exchange sent an answer this station cannot read")
                raw = raw[:PAGE]
                with self._lock:
                    if latest < self._after:  # the exchange started its numbers again
                        self._after = 0
                        continue
                    numbers = [i["number"] for i in raw if isinstance(i, dict)
                               and isinstance(i.get("number"), int) and i["number"] > self._after]
                    for original in raw:
                        item = checked_item(original)
                        if item is None:
                            log.warning("telex: an item from the exchange was not printed: %.200r",
                                        original)
                            continue
                        if item["number"] not in self._queued and item["number"] > self._after:
                            self._queued.add(item["number"])
                            self._queue.append(item)
                    self._after = max(numbers) if numbers else min(latest, self._after + 10)
                    if not self._queue:
                        self._save_after()
                if self._after >= latest:
                    break
            self.problem = ""
        except TelexError as exc:
            if exc.status == 401:
                self.problem = "the exchange does not recognize this station's number and key"
            else:
                self.problem = str(exc)
            log.warning("telex: %s", self.problem)

    # Printing

    def poll_seconds(self) -> float:
        return 10.0

    def is_quiet_time(self, when: datetime) -> bool:
        if self.quiet is None:
            return False
        minute = when.hour * 60 + when.minute
        start, end = self.quiet
        return start <= minute < end if start <= end else minute >= start or minute < end

    def visitor_came(self) -> None:
        pass

    def run(self, tty: Teletype, last_input: float) -> bool:
        """Print what has arrived. Returns True if anything was printed."""
        if self.is_quiet_time(self.now()):
            return False
        printed = False
        while True:
            with self._lock:
                item = self._queue.popleft() if self._queue else None
            if item is None:
                break
            if item.get("type") == "message" and item["from"] in self.block:
                self._acknowledge(item, receipt=False)
                continue
            if item.get("type") == "telegram":
                printed = self.web_telegram(tty, item) or printed
                continue
            if item.get("type") == "message" and self.filter and self.filter.check(item["text"]):
                log.info("telex %s from %s not printed: the word filter stopped it",
                         item["number"], item["from"])
                self._acknowledge(item, receipt=False)
                tty.start_line()
                tty.paragraph(f"FOR THE OPERATOR: A TELEX FROM {show_number(item['from'])} WAS NOT "
                              "PRINTED. THE WORD FILTER STOPPED IT.")
                printed = True
                continue
            tty.start_line()
            tty.newline()
            try:
                if item.get("type") == "receipt":
                    self.print_receipt(tty, item)
                else:
                    self.print_telex(tty, item)
            except PrintStopped:
                with self._lock:
                    self._queue.appendleft(item)  # print it again later
                raise
            self._acknowledge(item, receipt=True)
            if item.get("type") == "message":
                if self.received is not None:
                    self.received.add(item)
                self.last_sender = (item["from"], item.get("from_answerback", ""))
                if self.directory is not None:
                    self.directory.met(item["from"], item.get("from_answerback", ""))
            printed = True
        if printed:
            tty.quiet_codes = 0
        return printed

    def web_telegram(self, tty: Teletype, item: dict) -> bool:
        """A telegram from the web page: declined if the word filter stops it,
        held for the operator with [telegram] hold on, else typed. True if
        anything printed."""
        from .telegrams import print_web_telegram
        settings = self.config.get("telegram") or {}
        if telegram_access(settings.get("web", "off")) == "off":
            self._acknowledge(item, receipt=False, state="declined")
            return False
        if self.filter and self.filter.check(item["text"], item.get("to_name", ""),
                                             item.get("sender", "")):
            log.info("web telegram %s not printed: the word filter stopped it", item["ref"])
            self._acknowledge(item, receipt=False, state="declined")
            return False
        if settings.get("hold", False) and self.held is not None:
            self.held.add(item)
            self._acknowledge(item, receipt=False, state="held")
            tty.start_line()
            tty.paragraph("FOR THE OPERATOR: A TELEGRAM FROM THE WEB IS WAITING. SETTINGS, TELEX, "
                          "G PRINTS OR DECLINES IT.")
            return True
        try:
            print_web_telegram(tty, item, self.config)
        except PrintStopped:
            with self._lock:
                self._queue.appendleft(item)
            raise
        self._acknowledge(item, receipt=False, state="printed")
        return True

    def print_telex(self, tty: Teletype, item: dict) -> None:
        tty.ring("received")
        print_telex(tty, item, self.client.answerback)

    def print_receipt(self, tty: Teletype, item: dict) -> None:
        printed = datetime.fromtimestamp(item["printed"]) if item.get("printed") else self.now()
        far = f"{show_number(item['to'])} {item.get('to_answerback', '')}".strip()
        tty.paragraph(f"DELIVERED: YOUR TELEX {item['about']:04d} TO {far} "
                      f"PRINTED THERE {stamp(printed)}.")

    def _acknowledge(self, item: dict, receipt: bool, state: str | None = None) -> None:
        try:
            receipt = receipt and item.get("type") == "message"
            if state:
                self.client.delivered(item["number"], receipt=receipt, state=state)
            else:
                self.client.delivered(item["number"], receipt=receipt)
        except TelexError as exc:
            log.warning("telex: could not confirm message %s: %s", item["number"], exc)
        with self._lock:
            self._queued.discard(item["number"])
            if not self._queue:
                self._save_after()


__all__ = ["AREAS", "SIGNALS", "Directory", "Mailroom", "Received", "TelexClient", "TelexError",
           "default_answerback", "exchange_url", "profile_settings", "show_number"]
