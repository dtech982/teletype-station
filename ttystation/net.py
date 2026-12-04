"""Downloads with a firm time limit.

urllib's timeout covers each socket operation but not the DNS lookup, which
can hang for much longer on a poor connection. Running the request in a
thread and waiting at most `timeout` seconds bounds the whole thing, so a
visitor is never left waiting on a dead connection.
"""

from __future__ import annotations

import threading
import time
import urllib.request
from typing import Callable

MAX_BYTES = 5_000_000  # far more than any feed or forecast


class FetchError(Exception):
    """The download failed or took too long."""


def fetch(url: str, timeout: float, user_agent: str, headers: dict | None = None,
          check: Callable[[], None] | None = None) -> bytes:
    """GET url and return the body, or raise FetchError within about
    `timeout` seconds. `check` is called while waiting (e.g. tty.check_stop),
    so a stop request still works."""
    result: dict = {}

    def work() -> None:
        try:
            request = urllib.request.Request(url, headers={"User-Agent": user_agent, **(headers or {})})
            with urllib.request.urlopen(request, timeout=timeout) as response:
                result["data"] = response.read(MAX_BYTES + 1)
        except Exception as exc:  # reported in the caller's thread
            result["error"] = exc

    thread = threading.Thread(target=work, daemon=True, name="fetch")
    thread.start()
    deadline = time.monotonic() + timeout
    while thread.is_alive():
        if check:
            check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise FetchError(f"no answer from {url} within {timeout:g} s")
        thread.join(min(0.25, remaining))
    if "error" in result:
        raise FetchError(f"{url}: {result['error']}") from result["error"]
    if len(result["data"]) > MAX_BYTES:
        raise FetchError(f"{url}: reply too large")
    return result["data"]
