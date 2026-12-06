"""The relay: lets phones send art to the station through the hosted site.

Runs as Vercel Functions (api/*.py), standard library only. Phones and the
station never connect to each other; both talk to the relay, and the station
only makes outgoing requests.

    Phone (public)                         Station (its own key, or the owner's token)
    GET  /api/info                         POST /api/station  {"action": "health"}
    POST /api/jobs   {"code", "text"}      POST /api/station  {"action": "register", "code", "limits", "ttl"}
    GET  /api/jobs?code=K7HX               POST /api/station  {"action": "poll", "code"}
    POST /api/stop   {"code"}              POST /api/station  {"action": "report", "code", "state"}

Any station can use the relay without being given a secret: the first time,
it signs up with a key it made itself ({"action": "join", "key"}, no login)
and gets a station id. After that it sends X-Relay-Station: <id> and
Authorization: Bearer <its key>; the relay keeps only the key's SHA-256. A
code belongs to the station that registered it: no other station can collect
its picture or report on it. The relay's owner may instead send the
STATION_TOKEN, and may turn a station away ({"action": "ban", "station"},
with the EXCHANGE_OWNER_TOKEN). RELAY_OPEN=0 stops new sign-ups.

    Telex between stations (see exchange.py):   POST /api/telex

Storage is Upstash Redis. A code's record holds its state and, once sent, the
art text; it expires by itself and the text is dropped when printing ends.
Images never reach the relay.

For local testing without Vercel:  python -m ttystation.relay_server --token TEST
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import time
import urllib.request
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlsplit

from .jobs import JobError, Limits, page_info, print_codes, validate_art
from .ratelimit import BAD_CODE, REQUEST, SEND, MemoryStore, RateLimiter, Store
from .terminal import CHAR_TIME

log = logging.getLogger(__name__)

MAX_BODY = 64 * 1024
OWNER = "owner"        # the station id of whoever sends the STATION_TOKEN
STATION_DAYS = 400     # a station unused this long is forgotten (it signs up again by itself)
RELAY_JOIN = (5, 86400)        # sign-ups per address a day
RELAY_BAD_LOGIN = (20, 600)    # wrong station keys per address
STATION_CODES = (120, 3600)    # codes a signed-up station registers an hour (2 a minute)
STATION_REQUESTS = (6000, 3600)  # everything else a signed-up station asks, an hour
GRACE = 600            # seconds a finished record stays, so the page can show the outcome
MAX_TTL = 30 * 60      # longest wait a station may ask for
FINAL = ("done", "stopped", "cancelled", "expired")
STATION_STATES = ("printing",) + FINAL


# ── Storage ──────────────────────────────────────────────────────────────────

class UpstashStore:
    """Store backed by the Upstash Redis REST API."""

    def __init__(self, url: str, token: str, timeout: float = 5.0):
        self.url = url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def _post(self, path: str, payload: list) -> object:
        request = urllib.request.Request(
            self.url + path, data=json.dumps(payload).encode(), method="POST",
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            return json.load(response)

    def _command(self, *args: object) -> object:
        reply = self._post("", list(args))
        if "error" in reply:
            raise RuntimeError(f"Redis error: {reply['error']}")
        return reply.get("result")

    def get(self, key: str) -> str | None:
        return self._command("GET", key)

    def set(self, key: str, value: str, ex: int, nx: bool = False) -> bool:
        args = ["SET", key, value, "EX", max(1, int(ex))] + (["NX"] if nx else [])
        return self._command(*args) == "OK"

    def delete(self, key: str) -> None:
        self._command("DEL", key)

    def incr(self, key: str, ex: int) -> int:
        replies = self._post("/pipeline", [["INCR", key], ["EXPIRE", key, int(ex)]])
        return int(replies[0]["result"])


def store_from_env() -> Store | None:
    """The Upstash store, from whichever variable names the Vercel
    integration set. None if not configured."""
    for prefix in ("KV_REST_API", "UPSTASH_REDIS_REST"):
        url, token = os.environ.get(f"{prefix}_URL"), os.environ.get(f"{prefix}_TOKEN")
        if url and token:
            return UpstashStore(url, token)
    return None


# ── Relay logic ──────────────────────────────────────────────────────────────

def _note(message: str) -> None:
    """A line for the relay's log: on Vercel, printed (the Functions log shows
    it), so the owner can find a station's id to turn it away."""
    log.info(message)
    if os.environ.get("VERCEL"):
        print(message, flush=True)


def _code(value: object) -> str:
    if not isinstance(value, str):
        raise JobError(404, "Code not recognized.")
    return value.strip().upper()


class Relay:
    def __init__(self, store: Store, clock: Callable[[], float] = time.time):
        self.store = store
        self.clock = clock
        self.limiter = RateLimiter(store, clock)

    # Records

    def _load(self, code: str) -> dict | None:
        raw = self.store.get(f"tty:code:{code}")
        return json.loads(raw) if raw else None

    def _save(self, code: str, record: dict) -> None:
        remaining = record["expires"] + GRACE - self.clock()
        self.store.set(f"tty:code:{code}", json.dumps(record), max(1, int(remaining)))

    def _stop_requested(self, code: str) -> bool:
        return self.store.get(f"tty:stop:{code}") is not None

    def _state(self, code: str, record: dict) -> str:
        state = record["state"]
        if state in ("waiting", "ready") and self._stop_requested(code):
            return "cancelled"
        if state == "waiting" and self.clock() >= record["expires"]:
            return "expired"
        return state

    def _find(self, ip: str, code: str) -> dict:
        """The record for a visitor's code. Wrong codes count against the visitor."""
        record = self._load(code)
        if record is None:
            if self.limiter.hit("bad", ip, BAD_CODE):
                raise JobError(429, "Too many wrong codes. Please wait a few minutes.")
            raise JobError(404, "Code not recognized. Check the code printed on the Teletype.")
        return record

    def _visitor(self, ip: str) -> None:
        if self.limiter.hit("req", ip, REQUEST):
            raise JobError(429, "Too many requests. Please wait a few minutes.")
        if self.limiter.over("bad", ip, BAD_CODE):
            raise JobError(429, "Too many wrong codes. Please wait a few minutes.")

    # Phone side

    def info(self, ip: str = "", code: object = None) -> dict:
        """Limits for the page: the defaults, or with a code, the limits the
        station registered for it (its own settings, or a long print)."""
        limits = Limits()
        if code:
            self._visitor(ip)
            code = _code(code)
            limits = Limits(**self._find(ip, code)["limits"])
        return {**page_info(limits), "relay": True}

    def submit(self, ip: str, code: object, text: object) -> dict:
        self._visitor(ip)
        if self.limiter.hit("send", ip, SEND):
            raise JobError(429, "Too many pictures sent. Please wait a few minutes.")
        code = _code(code)
        record = self._find(ip, code)
        state = self._state(code, record)
        if state in ("expired", "cancelled"):
            raise JobError(404, "That code has expired. Press P on the Teletype for a new one.")
        if state != "waiting":
            raise JobError(409, "That code has already been used.")
        limits = Limits(**record["limits"])
        lines = validate_art(text, limits)
        # Only the first picture for a code is accepted, even if two arrive at once
        if not self.store.set(f"tty:claim:{code}", "1", record["expires"] + GRACE - self.clock(), nx=True):
            raise JobError(409, "That code has already been used.")
        record.update(state="ready", lines=lines)
        self._save(code, record)
        seconds = print_codes(lines, limits.variant, limits.cr_fill) * CHAR_TIME
        return {"status": "accepted", "seconds": round(seconds)}

    def status(self, ip: str, code: object) -> dict:
        self._visitor(ip)
        code = _code(code)
        return {"status": self._state(code, self._find(ip, code))}

    def stop(self, ip: str, code: object) -> dict:
        self._visitor(ip)
        code = _code(code)
        record = self._find(ip, code)
        state = self._state(code, record)
        if state in FINAL:
            return {"status": state}
        self.store.set(f"tty:stop:{code}", "1", record["expires"] + GRACE - self.clock())
        return {"status": "stopping" if state == "printing" else "cancelled"}

    # Stations: who is asking

    def join_station(self, ip: str, data: dict, open_joins: bool = True) -> dict:
        """A station signs up with a key it made itself; it gets an id."""
        import secrets
        from .exchange import key_hash
        if not open_joins:
            raise JobError(403, "This relay is not taking new stations now.")
        key = data.get("key")
        if not isinstance(key, str) or not 20 <= len(key) <= 200:
            raise JobError(400, "The station key is missing or too short.")
        if self.limiter.hit("relay-join", ip, RELAY_JOIN):
            raise JobError(429, "Too many new stations from this address today.")
        for _ in range(10):
            station = secrets.token_hex(6)
            record = json.dumps({"key_hash": key_hash(key), "joined": self.clock()})
            if self.store.set(f"tty:relay:station:{station}", record, STATION_DAYS * 86400, nx=True):
                _note(f"relay: new station {station}")  # the owner bans by this id
                return {"ok": True, "station": station}
        raise JobError(503, "Please try again.")

    def identify(self, headers: dict, ip: str, station_token: str | None) -> str:
        """The station making a request: OWNER for the STATION_TOKEN, else its id."""
        from .exchange import key_hash
        supplied = headers.get("authorization", "").removeprefix("Bearer ").strip()
        if station_token and supplied and hmac.compare_digest(supplied.encode(), station_token.encode()):
            return OWNER
        if self.limiter.over("relay-bad", ip, RELAY_BAD_LOGIN):
            raise JobError(429, "Too many wrong station keys from this address. Please wait a while.")
        station = str(headers.get("x-relay-station") or "")[:40]
        if station and self.store.get(f"tty:relay:banned:{station}"):
            raise JobError(403, "The relay's owner has turned this station away.")
        raw = self.store.get(f"tty:relay:station:{station}") if station else None
        if raw and supplied and hmac.compare_digest(json.loads(raw)["key_hash"], key_hash(supplied)):
            return station
        self.limiter.hit("relay-bad", ip, RELAY_BAD_LOGIN)
        raise JobError(401, "Station not recognized: sign up again, or check relay.token.")

    def ban(self, station: object) -> dict:
        station = str(station or "")[:40]
        if not station or station == OWNER:
            raise JobError(400, "Which station?")
        self.store.delete(f"tty:relay:station:{station}")
        self.store.set(f"tty:relay:banned:{station}", "1", STATION_DAYS * 86400)
        return {"ok": True, "banned": station}

    # Station side

    def station(self, data: dict, who: str = OWNER) -> dict:
        action = data.get("action")
        if who != OWNER and self.limiter.hit("relay-req", who, STATION_REQUESTS):
            raise JobError(429, "Too many requests from this station. Please wait a while.")
        if action == "health":
            return {"ok": True, "time": self.clock()}
        code = _code(data.get("code"))
        if action == "register":
            if who != OWNER:
                if self.limiter.hit("relay-codes", who, STATION_CODES):
                    raise JobError(429, "Too many codes from this station. Please wait a while.")
                raw = self.store.get(f"tty:relay:station:{who}")
                if raw:  # in use: keep it
                    self.store.set(f"tty:relay:station:{who}", raw, STATION_DAYS * 86400)
            ttl = min(MAX_TTL, max(60, int(data.get("ttl", 600))))
            limits = asdict(Limits(**{k: v for k, v in (data.get("limits") or {}).items()
                                      if k in Limits.__dataclass_fields__}))
            record = {"state": "waiting", "expires": self.clock() + ttl, "limits": limits, "lines": [],
                      "station": who}
            if not self.store.set(f"tty:code:{code}", json.dumps(record), ttl + GRACE, nx=True):
                raise JobError(409, "Code in use; choose another.")
            _note(f"relay: station {who} registered code {code}")
            return {"ok": True}
        record = self._load(code)
        if record is None or record.get("station", OWNER) != who:  # another station's: not here
            raise JobError(404, "Code not recognized.")
        if action == "poll":
            state = self._state(code, record)
            reply = {"state": state, "stop": self._stop_requested(code)}
            if state == "ready":
                reply["lines"] = record["lines"]
            return reply
        if action == "report":
            state = data.get("state")
            if state not in STATION_STATES:
                raise JobError(400, f"Unknown state {state!r}.")
            record["state"] = state
            if state in FINAL:
                record["lines"] = []  # the art is not kept once printing ends
                self.store.delete(f"tty:stop:{code}")
            self._save(code, record)
            return {"ok": True}
        raise JobError(400, f"Unknown action {action!r}.")


# ── HTTP ─────────────────────────────────────────────────────────────────────

ROUTES = {"/api/info": "info", "/api/jobs": "jobs", "/api/stop": "stop", "/api/station": "station",
          "/api/telex": "telex"}


def handle(relay: Relay | None, station_token: str | None, method: str, path: str,
           headers: dict, body: bytes, ip: str, owner_token: str | None = None,
           open_joins: bool = True) -> tuple[int, dict]:
    """One request, independent of the HTTP server. Returns (status, JSON body).
    station_token lets stations use the photo relay; owner_token (a separate
    secret) is the only thing that removes another station from the telex
    exchange or turns a station away from the relay. Other stations need
    neither: each signs up with its own key. open_joins False: no new ones."""
    parts = urlsplit(path)
    route = ROUTES.get(parts.path.rstrip("/"))
    if route is None:
        return 404, {"error": "Not found."}
    if relay is None:
        return 503, {"error": "The relay is not configured."}
    try:
        if len(body) > MAX_BODY:
            raise JobError(413, "Request too large.")
        data: dict = {}
        if method == "POST":
            try:
                data = json.loads(body or b"{}")
            except (ValueError, UnicodeDecodeError):
                raise JobError(400, "Request body must be JSON.") from None
            if not isinstance(data, dict):
                raise JobError(400, "Request body must be a JSON object.")

        if route == "info" and method == "GET":
            return 200, relay.info(ip, parse_qs(parts.query).get("code", [""])[0])
        if route == "jobs" and method == "GET":
            return 200, relay.status(ip, parse_qs(parts.query).get("code", [""])[0])
        if route == "jobs" and method == "POST":
            return 200, relay.submit(ip, data.get("code"), data.get("text"))
        if route == "stop" and method == "POST":
            return 200, relay.stop(ip, data.get("code"))
        if route == "telex" and method == "POST":  # the telex exchange between stations
            from .exchange import Exchange
            return 200, Exchange(relay.store, relay.clock).handle(data, headers, ip, owner_token)
        if route == "station" and method == "POST":
            action = data.get("action")
            if action == "join":
                return 200, relay.join_station(ip, data, open_joins)
            if action == "ban":
                if not owner_token:
                    raise JobError(403, "Turning stations away is switched off at this relay.")
                if relay.limiter.over("relay-bad", ip, RELAY_BAD_LOGIN):
                    raise JobError(429, "Too many wrong keys from this address. Please wait a while.")
                supplied = headers.get("authorization", "").removeprefix("Bearer ").strip()
                if not hmac.compare_digest(supplied.encode(), owner_token.encode()):
                    relay.limiter.hit("relay-bad", ip, RELAY_BAD_LOGIN)
                    raise JobError(401, "Only the relay's owner can turn a station away.")
                return 200, relay.ban(data.get("station"))
            return 200, relay.station(data, relay.identify(headers, ip, station_token))
        return 405, {"error": "Method not allowed."}
    except JobError as exc:
        return exc.status, {"error": exc.message}
    except Exception:
        log.exception("relay request failed")
        return 500, {"error": "The relay had a problem. Please try again."}


def client_ip(headers: dict, fallback: str) -> str:
    for name in ("x-vercel-forwarded-for", "x-forwarded-for", "x-real-ip"):
        value = headers.get(name)
        if value:
            return value.split(",")[0].strip()
    return fallback


class RelayHandler(BaseHTTPRequestHandler):
    """Request handler for Vercel's Python runtime (api/*.py use it as `handler`).
    The relay and token come from the environment unless a subclass sets them."""

    relay: Relay | None = None
    station_token: str | None = None
    owner_token: str | None = None
    open_joins: bool = True

    def _respond(self, method: str) -> None:
        relay, token, owner, open_joins = self.relay, self.station_token, self.owner_token, self.open_joins
        if relay is None:
            store = store_from_env()
            relay = Relay(store) if store else None
            token = os.environ.get("STATION_TOKEN")
            owner = os.environ.get("EXCHANGE_OWNER_TOKEN")
            open_joins = os.environ.get("RELAY_OPEN", "1").strip().lower() not in ("0", "false", "no", "off")
        length = int(self.headers.get("content-length") or 0)
        if length > MAX_BODY:
            status, reply = 413, {"error": "Request too large."}
        else:
            body = self.rfile.read(length) if length else b""
            headers = {k.lower(): v for k, v in self.headers.items()}
            ip = client_ip(headers, self.client_address[0] if self.client_address else "unknown")
            status, reply = handle(relay, token, method, self.path, headers, body, ip, owner, open_joins)
        data = json.dumps(reply).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        self._respond("GET")

    def do_POST(self) -> None:
        self._respond("POST")

    def log_message(self, fmt: str, *args) -> None:
        log.info("%s %s", self.address_string(), fmt % args)


# ── Local copy of the hosted site, for testing ───────────────────────────────

def dev_server(port: int, token: str | None, host: str = "127.0.0.1", owner_token: str | None = None,
               open_joins: bool = True):
    """The page plus the relay API with in-memory storage, like the Vercel
    deployment. Returns the server; call serve_forever() on it."""
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

    web_dir = Path(__file__).parent / "web"
    relay = Relay(MemoryStore())

    class DevHandler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(web_dir), **kwargs)

        def _api(self, method: str) -> bool:
            if not urlsplit(self.path).path.startswith("/api/"):
                return False
            RelayHandler._respond(self, method)  # same code path as on Vercel
            return True

        def do_GET(self) -> None:
            if not self._api("GET"):
                super().do_GET()

        def do_POST(self) -> None:
            if not self._api("POST"):
                self.send_error(405)

        def log_message(self, fmt: str, *args) -> None:
            pass

    DevHandler.relay = relay
    DevHandler.station_token = token
    DevHandler.owner_token = owner_token
    DevHandler.open_joins = open_joins
    return ThreadingHTTPServer((host, port), DevHandler)


def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description="Local copy of the hosted page and relay, for testing.")
    parser.add_argument("--port", type=int, default=3000)
    parser.add_argument("--token", help="the owner's station token (other stations sign up "
                                        "with their own keys)")
    parser.add_argument("--owner-token", help="lets the exchange's owner remove telex stations "
                                              "(default: no one can)")
    args = parser.parse_args()
    server = dev_server(args.port, args.token, owner_token=args.owner_token)
    print(f"relay test server on http://localhost:{args.port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
