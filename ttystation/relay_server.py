"""The relay: lets phones send art to the station through the hosted site.

Runs as Vercel Functions (api/*.py), standard library only. Phones and the
station never connect to each other; both talk to the relay, and the station
only makes outgoing requests.

    Phone (public)                         Station (needs the station token)
    GET  /api/info                         POST /api/station  {"action": "health"}
    POST /api/jobs   {"code", "text"}      POST /api/station  {"action": "register", "code", "limits", "ttl"}
    GET  /api/jobs?code=K7HX               POST /api/station  {"action": "poll", "code"}
    POST /api/stop   {"code"}              POST /api/station  {"action": "report", "code", "state"}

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

    # Station side

    def station(self, data: dict) -> dict:
        action = data.get("action")
        if action == "health":
            return {"ok": True, "time": self.clock()}
        code = _code(data.get("code"))
        if action == "register":
            ttl = min(MAX_TTL, max(60, int(data.get("ttl", 600))))
            limits = asdict(Limits(**{k: v for k, v in (data.get("limits") or {}).items()
                                      if k in Limits.__dataclass_fields__}))
            record = {"state": "waiting", "expires": self.clock() + ttl, "limits": limits, "lines": []}
            if not self.store.set(f"tty:code:{code}", json.dumps(record), ttl + GRACE, nx=True):
                raise JobError(409, "Code in use; choose another.")
            return {"ok": True}
        record = self._load(code)
        if record is None:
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
           headers: dict, body: bytes, ip: str, owner_token: str | None = None) -> tuple[int, dict]:
    """One request, independent of the HTTP server. Returns (status, JSON body).
    station_token lets stations use the photo relay; owner_token (a separate
    secret) is the only thing that removes another station from the telex
    exchange, so sharing the relay never shares that."""
    parts = urlsplit(path)
    route = ROUTES.get(parts.path.rstrip("/"))
    if route is None:
        return 404, {"error": "Not found."}
    if relay is None or not station_token:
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
            supplied = headers.get("authorization", "").removeprefix("Bearer ").strip()
            if not hmac.compare_digest(supplied.encode(), station_token.encode()):
                return 401, {"error": "Station token rejected."}
            return 200, relay.station(data)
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

    def _respond(self, method: str) -> None:
        relay, token, owner = self.relay, self.station_token, self.owner_token
        if relay is None:
            store = store_from_env()
            relay = Relay(store) if store else None
            token = os.environ.get("STATION_TOKEN")
            owner = os.environ.get("EXCHANGE_OWNER_TOKEN")
        length = int(self.headers.get("content-length") or 0)
        if length > MAX_BODY:
            status, reply = 413, {"error": "Request too large."}
        else:
            body = self.rfile.read(length) if length else b""
            headers = {k.lower(): v for k, v in self.headers.items()}
            ip = client_ip(headers, self.client_address[0] if self.client_address else "unknown")
            status, reply = handle(relay, token, method, self.path, headers, body, ip, owner)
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

def dev_server(port: int, token: str, host: str = "127.0.0.1", owner_token: str | None = None):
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
    return ThreadingHTTPServer((host, port), DevHandler)


def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description="Local copy of the hosted page and relay, for testing.")
    parser.add_argument("--port", type=int, default=3000)
    parser.add_argument("--token", required=True, help="station token the station must send")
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
