"""Station side of the relay: pairing codes and jobs through the hosted site.

RelayBoard offers the same steps as the local JobBoard (issue, wait,
start_printing, finish), so the photo program can use either. Every request
goes out from the station; nothing on the internet connects in.

A station needs no secret from anyone to use the relay. The relay's owner
sets relay.token (the STATION_TOKEN); any other station signs up by itself the
first time, with a key it makes, and keeps its id and key in [relay]
station_id and station_key, as a telex station keeps its key.
"""

from __future__ import annotations

import json
import logging
import socket
import threading
import time
import urllib.error
import urllib.request
from dataclasses import asdict
from typing import Callable

from .jobs import Limits, generate_code

log = logging.getLogger(__name__)


class RelayError(Exception):
    """The relay could not be reached or refused the request. status: the
    HTTP status if the relay answered, else None."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def lan_address() -> str | None:
    """This computer's address on the local network, or None. Connecting a UDP
    socket sends nothing; it only picks the interface a packet would use."""
    for target in ("192.0.2.1", "10.255.255.255"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((target, 9))
                address = s.getsockname()[0]
            if address and not address.startswith("127."):
                return address
        except OSError:
            continue
    return None


class RelayBoard:
    def __init__(self, url: str, token: str = "", limits: Limits | None = None,
                 timeout: float = 5.0, check_timeout: float = 3.0,
                 poll_seconds: float = 1.5, offline_after: float = 15.0,
                 clock: Callable[[], float] = time.monotonic, public_url: str | None = None,
                 station_id: str = "", station_key: str = "",
                 save_identity: Callable[[str, str], None] | None = None, may_sign_up: bool = True):
        self.url = url.rstrip("/")
        self.public_url = public_url or self.url  # the address printed for visitors
        self.token = token.strip()  # a pasted token often brings a space or line break along
        self.station_id = station_id.strip()
        self.station_key = station_key.strip()
        self.save_identity = save_identity  # called with (id, key) after signing up
        self.may_sign_up = may_sign_up  # False: only check (ttystation doctor)
        self._identity_lock = threading.Lock()
        self.problem = ""  # why the last health check failed, in plain words
        self.limits = limits or Limits()
        self.timeout = timeout
        self.check_timeout = check_timeout
        self.poll_seconds = poll_seconds
        self.offline_after = offline_after
        self.clock = clock
        self.stop_printing: Callable[[str], None] | None = None
        self._watchers: dict[str, threading.Event] = {}
        self._ttl: dict[str, float] = {}

    # HTTP

    def _post(self, payload: dict, headers: dict, timeout: float | None) -> dict:
        request = urllib.request.Request(
            f"{self.url}/api/station", data=json.dumps(payload).encode(), method="POST",
            headers={**headers, "Content-Type": "application/json", "User-Agent": "ttystation"})
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            try:
                message = json.load(exc).get("error", "")
            except Exception:
                message = ""
            raise RelayError(f"relay answered {exc.code} {message}".strip(), exc.code) from None
        except (OSError, ValueError) as exc:  # no network, timeout, bad reply
            raise RelayError(f"relay unreachable: {exc}") from None

    def _sign_up(self, timeout: float | None) -> None:
        """Get a station id for a key made here. The key never leaves except
        to this relay, which keeps only its fingerprint."""
        import secrets
        key = secrets.token_urlsafe(24)
        reply = self._post({"action": "join", "key": key}, {}, timeout)
        station = reply.get("station") if isinstance(reply, dict) else None
        if not isinstance(station, str) or not station:
            raise RelayError("the relay gave an unexpected answer")
        self.station_id, self.station_key = station, key
        log.info("signed up with the relay at %s as station %s", self.url, station)
        if self.save_identity:
            try:
                self.save_identity(station, key)
            except Exception as exc:  # it still works until the station restarts
                log.warning("could not save the relay sign-up: %s", exc)

    def _call(self, payload: dict, timeout: float | None = None) -> dict:
        if self.token:
            return self._post(payload, {"Authorization": f"Bearer {self.token}"}, timeout)
        with self._identity_lock:
            if not self.station_id:
                if not self.may_sign_up:
                    raise RelayError("this station has not signed up with the relay yet")
                self._sign_up(timeout)
        try:
            return self._post(payload, self._keyed(), timeout)
        except RelayError as exc:
            if exc.status != 401 or not self.may_sign_up:
                raise
        # The relay has forgotten this station (a year unused, or its storage
        # was emptied): sign up again, once.
        with self._identity_lock:
            log.warning("the relay no longer knows station %s; signing up again", self.station_id)
            self._sign_up(timeout)
        return self._post(payload, self._keyed(), timeout)

    def _keyed(self) -> dict:
        return {"X-Relay-Station": self.station_id, "Authorization": f"Bearer {self.station_key}"}

    def healthy(self) -> bool:
        """True if the relay answers, accepts the token, and answers quickly
        enough to be worth using (a poor connection falls back to Wi-Fi)."""
        # In a thread: the socket timeout does not cover the DNS lookup, which
        # can hang on a bad connection. Give up after check_timeout regardless.
        result: list = []

        def check() -> None:
            try:
                ok = self._call({"action": "health"}, timeout=self.check_timeout).get("ok") is True
                problems.append("" if ok else "the relay gave an unexpected answer")
            except RelayError as exc:
                log.warning("relay check failed: %s", exc)
                if exc.status == 401 and self.token:
                    problems.append("the relay rejected the token: relay.token does not match "
                                    "STATION_TOKEN on Vercel")
                elif exc.status == 403:
                    problems.append(f"the relay does not accept this station ({exc})")
                elif exc.status == 429:
                    problems.append(f"the relay is busy for this station ({exc})")
                elif exc.status is not None:
                    problems.append(f"the relay answered with an error ({exc})")
                else:
                    problems.append(f"the relay could not be reached ({exc})")

        problems: list[str] = []
        thread = threading.Thread(target=check, daemon=True, name="relay-check")
        thread.start()
        thread.join(self.check_timeout)
        if not problems:
            log.warning("relay did not answer within %.1f s; using local Wi-Fi instead", self.check_timeout)
            problems.append(f"the relay did not answer within {self.check_timeout:g} seconds")
        self.problem = problems[0]
        return not self.problem

    # Same steps as JobBoard

    def issue(self, ttl: float, limits: Limits | None = None) -> str:
        """Register a new code with the relay, with its own limits if given."""
        for _ in range(5):
            code = generate_code()
            try:
                self._call({"action": "register", "code": code, "ttl": int(ttl),
                            "limits": asdict(limits or self.limits)})
                self._ttl[code] = ttl
                return code
            except RelayError as exc:
                if "409" not in str(exc):  # 409: code taken, try another
                    raise
        raise RelayError("could not register a code")

    def wait(self, code: str, check: Callable[[], None] = lambda: None) -> tuple[str, list[str]]:
        """Poll for the job. Returns (outcome, lines): 'job', 'cancelled',
        'expired', or 'offline' when the relay has been unreachable for
        offline_after seconds."""
        deadline = self.clock() + self._ttl.get(code, 600)
        last_ok = self.clock()
        while True:
            check()
            try:
                reply = self._call({"action": "poll", "code": code})
                last_ok = self.clock()
            except RelayError as exc:
                log.warning("relay poll failed: %s", exc)
                if self.clock() - last_ok >= self.offline_after:
                    return "offline", []
                reply = None
            if reply is not None:
                state = reply.get("state")
                if state == "ready":
                    return "job", list(reply.get("lines") or [])
                if state == "cancelled" or reply.get("stop"):
                    self.finish(code, "cancelled")
                    return "cancelled", []
                if state in ("expired", "done", "stopped"):
                    self.finish(code, "expired")
                    return "expired", []
            if self.clock() >= deadline:
                self.finish(code, "expired")
                return "expired", []
            self._sleep(check)

    def _sleep(self, check: Callable[[], None]) -> None:
        """Wait one poll interval in short steps, so a stop is noticed quickly."""
        end = time.monotonic() + self.poll_seconds
        while time.monotonic() < end:
            check()
            time.sleep(min(0.25, max(0.0, end - time.monotonic())))

    def start_printing(self, code: str) -> None:
        self._report(code, "printing")
        done = threading.Event()
        self._watchers[code] = done
        threading.Thread(target=self._watch, args=(code, done), daemon=True,
                         name=f"relay-stop-{code}").start()

    def _watch(self, code: str, done: threading.Event) -> None:
        """While printing, check for the page's stop button."""
        while not done.wait(self.poll_seconds):
            try:
                reply = self._call({"action": "poll", "code": code})
            except RelayError:
                continue  # offline: Ctrl+C on the laptop still stops it
            if reply.get("stop") and self.stop_printing:
                self.stop_printing(f"stop button on the photo page (code {code})")
                return

    def finish(self, code: str, state: str) -> None:
        watcher = self._watchers.pop(code, None)
        if watcher:
            watcher.set()
        self._report(code, state)

    def _report(self, code: str, state: str) -> None:
        try:
            self._call({"action": "report", "code": code, "state": state})
        except RelayError as exc:
            log.warning("could not report %s for %s: %s", state, code, exc)
