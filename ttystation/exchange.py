"""The telex exchange: Teletype stations sending each other telexes.

It works like the Telex network did. Every station has a telex number,
assigned by the exchange (an area code and four figures, written 910 4271),
and an answerback: up to 20 characters, starting with the station's own four
figures, e.g. 4271 MUSEUM SEA. Dialing a number gives the far station's
answerback, or a service signal:

    NP   no such number (not, or no longer, on the exchange)
    NA   correspondence to this subscriber is not admitted

The exchange holds each telex until the receiving station prints it (at most
KEEP_DAYS), then tells the sender it was delivered. Stations only ever make
outgoing requests, so a station behind any home or museum network can take
part.

Each station decides who may write to it ("accept"):

    open       anyone; but a station it has never written to can send it only
               STRANGER messages a day, until it writes back
    known      only stations it has written to, and its approved list
    approved   only its approved list

and keeps a block list: telexes from those numbers are dropped without the
sender being told, so a blocked sender has no reason to try another way.

    POST /api/telex {"action": "join", "area", "key", "name", "place", ...}  (no login)
    POST /api/telex {"action": "whoami" | "profile" | "dial" | "enquiry" | "status"
                     | "send" | "inbox" | "delivered" | "leave", ...}
                    headers: X-Telex-Number: 9104271, Authorization: Bearer <station key>
    POST /api/telex {"action": "remove", "number"}
                    (the exchange's owner only: Authorization: Bearer <EXCHANGE_OWNER_TOKEN>;
                    with no such token set, no station can be removed by anyone else)

"leave" takes a station off the network at its own request. Its number is
retired, as with "remove": a new station never inherits someone's old number.

A station's key is chosen by the station when it joins; the exchange keeps
only its SHA-256. Only Store's get/set/delete/incr are used.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import time
from typing import Callable

from .jobs import JobError
from .ratelimit import RateLimiter, Store

# The network's own area codes, in the style of the TWX network's 710, 810, 910.
AREAS = {
    "710": "NORTH AMERICA, EAST",
    "810": "NORTH AMERICA, CENTRAL",
    "910": "NORTH AMERICA, WEST",
    "210": "LATIN AMERICA",
    "310": "EUROPE",
    "410": "AFRICA AND THE MIDDLE EAST",
    "510": "ASIA",
    "610": "OCEANIA",
}
ACCEPT = ("open", "known", "approved")

KEEP_DAYS = 7
KEEP = KEEP_DAYS * 86400
FOREVER = 10 * 365 * 86400      # station records and counters ("until removed")
ONLINE_SECONDS = 600            # checked in this recently: on line
PER_POLL = 10                   # telexes handed out per inbox call
MAX_TEXT = 1000                 # about 3 minutes of printing
MAX_LINES = 20
MAX_FIELD = 40                  # names and places
MAX_ANSWERBACK = 20             # as on the answerback drum
MAX_LIST = 200                  # approved and block lists
MAX_CONTACTS = 500
ENQUIRY_RESULTS = 10
# Letters, figures and the punctuation every Baudot machine (US or ITA2) has.
ALLOWED = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 .,-?:'()/")
NUMBER = re.compile(r"^\d{7}$")

# (limit, window in seconds)
JOIN = (5, 86400)               # new numbers per address per day
SEND = (30, 3600)               # telexes a station sends per hour
SEND_TO = (10, 3600)            # from one station to one other per hour
STRANGER = (2, 86400)           # to a station that has never written to the sender
LOOKUP = (60, 3600)             # dials and enquiries per station per hour
BAD_LOGIN = (20, 600)           # wrong numbers or keys per address: no guessing at scale
REQUESTS = (900, 3600)          # everything one station asks, per hour (polling is ~30)
MAX_DIRECTORY = 5000            # listed stations; past this, new stations join unlisted


def key_hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def clean_text(value: object, limit: int) -> str:
    """Capitals and characters every machine can print, spaces tidied."""
    if not isinstance(value, str):
        return ""
    text = "".join(ch for ch in value.upper().replace("\n", " ") if ch in ALLOWED)
    return re.sub(r" {2,}", " ", text).strip()[:limit]


def clean_message(value: object) -> str:
    """A telex's text: lines kept, each cleaned, blank lines at the ends dropped."""
    if not isinstance(value, str):
        return ""
    lines = [clean_text(line, MAX_TEXT) for line in value.split("\n")][:MAX_LINES]
    while lines and not lines[-1]:
        lines.pop()
    while lines and not lines[0]:
        lines.pop(0)
    return "\n".join(lines)[:MAX_TEXT].strip()


def normal_number(value: object) -> str | None:
    """'910 4271', '910-4271' -> '9104271'; None if not a telex number."""
    digits = re.sub(r"[\s-]", "", value) if isinstance(value, str) else ""
    return digits if NUMBER.match(digits) else None


def valid_number(value: object) -> str:
    number = normal_number(value)
    if number is None:
        raise JobError(400, "A telex number is 7 figures, e.g. 910 4271.")
    return number


def clean_answerback(value: object, number: str) -> str:
    """Up to 20 characters, always starting with the station's own figures,
    so an answerback cannot pass for another station's."""
    figures = number[3:]
    text = clean_text(value, MAX_ANSWERBACK)
    if not text.startswith(figures + " ") and text != figures:
        text = f"{figures} {text}".strip()
    return text[:MAX_ANSWERBACK].strip()


def default_answerback(number: str, name: str, place: str) -> str:
    """'4271 MUSEUM SEA': the figures, the name (whole words), a place code, in 20."""
    figures = number[3:]
    code = re.sub(r"[^A-Z]", "", place.upper())[:3]
    room = MAX_ANSWERBACK - len(figures) - 1 - (len(code) + 1 if code else 0)
    words: list[str] = []
    for word in clean_text(name, MAX_FIELD).split():
        if len(" ".join(words + [word])) > room:
            break
        words.append(word)
    while words and words[-1] in ("OF", "THE", "AND", "&"):
        words.pop()
    if not words:  # one long word: cut it
        words = [clean_text(name, MAX_FIELD)[:max(room, 0)]]
    return " ".join(part for part in (figures, *words, code) if part)[:MAX_ANSWERBACK]


def clean_numbers(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    numbers = [n for n in (normal_number(v) for v in value) if n]
    return list(dict.fromkeys(numbers))[:MAX_LIST]


class Exchange:
    def __init__(self, store: Store, clock: Callable[[], float] = time.time):
        self.store = store
        self.clock = clock
        self.limiter = RateLimiter(store, clock, prefix="tty:telex:rl:")

    # Records

    def _get(self, key: str, default=None):
        raw = self.store.get(f"tty:telex:{key}")
        return json.loads(raw) if raw else default

    def _put(self, key: str, value, ex: int = FOREVER, nx: bool = False) -> bool:
        return self.store.set(f"tty:telex:{key}", json.dumps(value), ex, nx=nx)

    def _station(self, number: str) -> dict | None:
        return self._get(f"station:{number}")

    def _list(self, record: dict | None, number: str) -> None:
        """Keep the public directory in step: listed stations only."""
        directory = self._get("directory", {})
        if record and record["listed"] and (number in directory or len(directory) < MAX_DIRECTORY):
            directory[number] = {k: record[k] for k in ("answerback", "name", "place")}
        else:
            directory.pop(number, None)
        self._put("directory", directory)

    def _state(self, number: str) -> str:
        if self.store.get(f"tty:telex:seen:{number}") is None:
            return "offline"
        return "absent" if self.store.get(f"tty:telex:abs:{number}") else "online"

    def _contacts(self, number: str) -> list[str]:
        return self._get(f"contacts:{number}", [])

    def _post(self, to: str, item: dict) -> int:
        number = self.store.incr(f"tty:telex:seq:{to}", FOREVER)
        self._put(f"msg:{to}:{number}", {**item, "number": number}, KEEP)
        return number

    # Requests

    def handle(self, data: dict, headers: dict, ip: str, owner_token: str | None) -> dict:
        """owner_token: the EXCHANGE_OWNER_TOKEN, which alone removes other
        stations; None or empty switches that off."""
        action = data.get("action")
        if action == "join":
            return self.join(ip, data)
        if action == "remove":
            if not owner_token:
                raise JobError(403, "Removing stations is switched off at this exchange.")
            if self.limiter.over("bad-login", ip, BAD_LOGIN):
                raise JobError(429, "Too many failed logins from this address. Please wait a while.")
            supplied = headers.get("authorization", "").removeprefix("Bearer ").strip()
            if not hmac.compare_digest(supplied.encode(), owner_token.encode()):
                self.limiter.hit("bad-login", ip, BAD_LOGIN)
                raise JobError(401, "Only the exchange's owner can remove a station.")
            return self.remove(data.get("number"))
        if self.limiter.over("bad-login", ip, BAD_LOGIN):
            raise JobError(429, "Too many failed logins from this address. Please wait a while.")
        try:
            me = self.login(headers)
        except JobError:
            self.limiter.hit("bad-login", ip, BAD_LOGIN)
            raise
        if self.limiter.hit("requests", me["number"], REQUESTS):
            raise JobError(429, "Too many requests from this station. Please wait a while.")
        if action == "whoami":
            return self.public(me)
        if action == "leave":
            return self.remove(me["number"])
        if action == "profile":
            return self.profile(me, data)
        if action == "dial":
            self._lookup_limit(me)
            return self.dial(me, valid_number(data.get("number")))
        if action == "enquiry":
            self._lookup_limit(me)
            return self.enquiry(data.get("query"))
        if action == "status":
            return self.status(data.get("numbers"))
        if action == "send":
            return self.send(me, data)
        if action == "inbox":
            return self.inbox(me["number"], data.get("after"), bool(data.get("absent")))
        if action == "delivered":
            return self.delivered(me, data.get("number"), bool(data.get("receipt", True)))
        raise JobError(400, f"Unknown action {action!r}.")

    def _lookup_limit(self, me: dict) -> None:
        if self.limiter.hit("lookup", me["number"], LOOKUP):
            raise JobError(429, "Too many numbers dialed. Please wait a while.")

    @staticmethod
    def public(record: dict) -> dict:
        return {k: v for k, v in record.items() if k != "key_hash"}

    def _apply_profile(self, record: dict, data: dict) -> dict:
        number = record["number"]
        if "name" in data:
            record["name"] = clean_text(data.get("name"), MAX_FIELD) or record.get("name") or "STATION"
        if "place" in data:
            record["place"] = clean_text(data.get("place"), MAX_FIELD)
        if "answerback" in data or "answerback" not in record:
            given = data.get("answerback") or default_answerback(number, record["name"],
                                                                  record["place"])
            record["answerback"] = clean_answerback(given, number)
        if "listed" in data:
            record["listed"] = bool(data["listed"])
        if "accept" in data:
            record["accept"] = data["accept"] if data["accept"] in ACCEPT else "open"
        for field in ("approved", "block"):
            if field in data:
                record[field] = clean_numbers(data[field])
        return record

    def join(self, ip: str, data: dict) -> dict:
        """A new station: the exchange assigns it a number in its area."""
        area = data.get("area")
        if area not in AREAS:
            raise JobError(400, f"Choose an area code: {', '.join(AREAS)}.")
        key = data.get("key")
        if not isinstance(key, str) or not 20 <= len(key) <= 200:
            raise JobError(400, "The station key is missing or too short.")
        if self.limiter.hit("join", ip, JOIN):
            raise JobError(429, "Too many new stations from this address today.")
        for _ in range(50):
            number = f"{area}{1000 + secrets.randbelow(9000)}"
            if self.store.get(f"tty:telex:banned:{number}"):
                continue
            record = {"number": number, "key_hash": key_hash(key), "joined": self.clock(),
                      "name": "STATION", "place": "", "listed": True, "accept": "open",
                      "approved": [], "block": []}
            record = self._apply_profile(record, {"name": "", **data, "key": None})
            if self._put(f"station:{number}", record, nx=True):
                self._list(record, number)
                return self.public(record)
        raise JobError(503, "No free numbers in that area. Try again, or another area.")

    def login(self, headers: dict) -> dict:
        number = normal_number(headers.get("x-telex-number") or "")
        key = headers.get("authorization", "").removeprefix("Bearer ").strip()
        record = self._station(number) if number else None
        if record is None or not key or not hmac.compare_digest(record["key_hash"], key_hash(key)):
            raise JobError(401, "Telex number or station key not recognized.")
        return record

    def profile(self, me: dict, data: dict) -> dict:
        """A station's settings: name, place, answerback, listing, who it accepts."""
        record = self._apply_profile(dict(me), data)
        self._put(f"station:{me['number']}", record)
        self._list(record, me["number"])
        return self.public(record)

    def _admits(self, me: str, to: dict) -> str | None:
        """None if `to` accepts telexes from `me`; else NA, BLOCKED (to be
        dropped in silence) or LIMIT (a stranger's daily allowance is used)."""
        if me in to.get("block", []):
            return "BLOCKED"
        known = me in to.get("approved", []) or me in self._contacts(to["number"])
        accept = to.get("accept", "open")
        if accept == "approved" and me not in to.get("approved", []):
            return "NA"
        if accept == "known" and not known:
            return "NA"
        if accept == "open" and not known and \
                self.limiter.over("stranger", f"{me}>{to['number']}", STRANGER):
            return "LIMIT"
        return None

    def _limit_error(self) -> JobError:
        return JobError(429, f"That station takes {STRANGER[0]} telexes a day from stations it "
                             "has not written to. Try again tomorrow.")

    def dial(self, me: dict, number: str) -> dict:
        """What dialing a number gives: the far station's answerback, or a
        service signal."""
        if number == me["number"]:
            raise JobError(400, "That is this station's own number.")
        to = self._station(number)
        if to is None:
            return {"signal": "NP"}
        verdict = self._admits(me["number"], to)
        if verdict == "NA":
            return {"signal": "NA"}
        if verdict == "LIMIT":
            raise self._limit_error()
        return {"number": number, "answerback": to["answerback"], "state": self._state(number)}

    def enquiry(self, query: object) -> dict:
        """Listed stations whose name, place or answerback has every word asked."""
        words = clean_text(query, 60).split()
        if not words or max(len(w) for w in words) < 3:
            raise JobError(400, "Ask for a name or place of 3 letters or more.")
        found = []
        for number, entry in sorted(self._get("directory", {}).items()):
            text = f"{entry['answerback']} {entry['name']} {entry['place']}"
            if all(w in text for w in words):
                found.append({"number": number, **entry, "state": self._state(number)})
                if len(found) == ENQUIRY_RESULTS:
                    break
        return {"stations": found}

    def status(self, numbers: object) -> dict:
        """The current answerback and state of the stations in a personal directory."""
        out = {}
        for number in clean_numbers(numbers)[:50]:
            record = self._station(number)
            if record:
                out[number] = {"answerback": record["answerback"], "state": self._state(number)}
        return {"stations": out}

    def send(self, me: dict, data: dict) -> dict:
        number = valid_number(data.get("to"))
        if number == me["number"]:
            raise JobError(400, "A station cannot send to itself.")
        to = self._station(number)
        if to is None:
            return {"signal": "NP"}
        text = clean_message(data.get("text"))
        if not text:
            raise JobError(400, "The telex is empty.")
        verdict = self._admits(me["number"], to)
        if verdict == "NA":
            return {"signal": "NA"}
        if verdict == "LIMIT":
            raise self._limit_error()
        if self.limiter.hit("send", me["number"], SEND) or \
                self.limiter.hit("send-to", f"{me['number']}>{number}", SEND_TO):
            raise JobError(429, "Too many telexes sent. Please wait a while.")
        known = me["number"] in to.get("approved", []) or me["number"] in self._contacts(number)
        if not known:
            self.limiter.hit("stranger", f"{me['number']}>{number}", STRANGER)
        contacts = self._contacts(me["number"])
        if number not in contacts:
            self._put(f"contacts:{me['number']}", (contacts + [number])[-MAX_CONTACTS:])
        item = {"type": "message", "from": me["number"], "from_answerback": me["answerback"],
                "to": number, "to_answerback": to["answerback"], "text": text, "sent": self.clock()}
        if verdict == "BLOCKED":  # numbered as usual, but never stored: it is not printed
            sequence = self.store.incr(f"tty:telex:seq:{number}", FOREVER)
        else:
            sequence = self._post(number, item)
        return {"to": number, "answerback": to["answerback"], "number": sequence,
                "state": self._state(number)}

    def inbox(self, number: str, after: object, absent: bool) -> dict:
        """Telexes numbered after `after`, oldest first. Also marks the station
        on line (and absent, during its quiet hours)."""
        self.store.set(f"tty:telex:seen:{number}", "1", ONLINE_SECONDS)
        if absent:
            self.store.set(f"tty:telex:abs:{number}", "1", ONLINE_SECONDS)
        else:
            self.store.delete(f"tty:telex:abs:{number}")
        latest = int(self.store.get(f"tty:telex:seq:{number}") or 0)
        after = after if isinstance(after, int) and 0 <= after <= latest else 0
        items = []
        for n in range(after + 1, min(latest, after + PER_POLL) + 1):
            item = self._get(f"msg:{number}:{n}")
            if item:  # gone: printed already, expired, or never stored
                items.append(item)
        return {"latest": latest, "items": items}

    def delivered(self, me: dict, n: object, receipt: bool) -> dict:
        """The station printed telex `n`: delete it, and tell the sender
        (unless the receiving station chose not to)."""
        if not isinstance(n, int):
            raise JobError(400, "Which telex?")
        key = f"msg:{me['number']}:{n}"
        item = self._get(key)
        if item is None:
            return {"ok": True}
        self.store.delete(f"tty:telex:{key}")
        if receipt and item.get("type") == "message" and self._station(item["from"]):
            self._post(item["from"], {"type": "receipt", "to": me["number"],
                                      "to_answerback": me["answerback"], "about": n,
                                      "printed": self.clock()})
        return {"ok": True}

    def remove(self, number: object) -> dict:
        number = valid_number(number)
        self.store.delete(f"tty:telex:station:{number}")
        self.store.set(f"tty:telex:banned:{number}", "1", FOREVER)
        self._list(None, number)
        return {"ok": True, "removed": number}
