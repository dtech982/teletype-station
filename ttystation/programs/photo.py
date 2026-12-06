"""Print your photo: the visitor converts a picture to characters on the web
page, pairs it with a code the Teletype prints, and the machine prints it.

Two ways for the picture to arrive (see __main__ for how they are set up):

- relay: the hosted site (e.g. teletype-station.vercel.app). Works from any
  phone, on any network. Used when the station's internet connection is good.
- local: the station's own page on this computer, reachable from phones on the
  same Wi-Fi. Used when there is no relay, or no or poor internet, and taken
  over mid-wait if the connection drops.
"""

from __future__ import annotations

import logging
import sys

from dataclasses import replace

from ..jobs import MAX_PRINT_MINUTES, Limits, print_codes
from ..relay_client import RelayError
from ..terminal import CHAR_TIME, PrintStopped, Teletype
from ..text import stamp
from .base import Program

log = logging.getLogger(__name__)


def short_url(url: str) -> str:
    """The address as a visitor types it: browsers add http:// themselves,
    so leave it off, along with any trailing slash."""
    for scheme in ("http://", "https://"):
        if url.lower().startswith(scheme):
            url = url[len(scheme):]
    return url.rstrip("/").upper()


def _operator(message: str) -> None:
    print(f"\n[photo] {message}", file=sys.stderr)


class PhotoProgram(Program):
    key = "P"
    title = "PRINT YOUR PHOTO"

    def long_limits(self, limits: Limits) -> Limits:
        """An operator's long print: longer and taller than a visitor's, but
        never past the hard ceiling in jobs.MAX_PRINT_MINUTES."""
        return replace(limits, max_seconds=self.settings["long_minutes"] * 60,
                       max_lines=self.settings["long_lines"])

    def run(self, tty: Teletype, long: bool = False) -> None:
        """long: issue a code that allows a long print (LONGPHOTO at the menu)."""
        relay = self.services.get("relay")
        local = self.services.get("jobs")
        ttl = self.settings["wait_minutes"] * 60

        def issue(board):
            return board.issue(ttl, self.long_limits(board.limits) if long else None)

        board = code = None
        if relay is not None:
            if relay.healthy():
                try:
                    code = issue(relay)
                    board = relay
                except RelayError as exc:
                    log.warning("relay registration failed: %s", exc)
            if board is None:
                _operator(f"not using the internet relay: {relay.problem or 'it could not take the photo'}; "
                          "using the local Wi-Fi page")
        if board is None:
            if local is None:
                tty.line("PHOTO PRINTING IS NOT AVAILABLE RIGHT NOW. SORRY.")
                return
            board, code = local, issue(local)

        if long:
            minutes = min(self.settings["long_minutes"], MAX_PRINT_MINUTES)
            tty.line(f"LONG PRINT: THIS CODE ALLOWS UP TO {minutes:g} MINUTES.")
        self.announce(tty, board, code)
        outcome, lines = self.wait(tty, board, code)

        if outcome == "offline":
            _operator("internet relay lost while waiting; switched to the local Wi-Fi page")
            if local is None:
                tty.line("THE CONNECTION WAS LOST. PLEASE TRY AGAIN LATER.")
                return
            tty.ring("attention")  # the visitor must switch to the Wi-Fi address
            tty.line("THE CONNECTION WAS LOST. USE THIS INSTEAD:")
            board, code = local, issue(local)
            self.announce(tty, board, code)
            outcome, lines = self.wait(tty, board, code)

        if outcome == "cancelled":
            tty.line("CANCELLED FROM THE WEB PAGE. RETURNING TO MENU.")
            return
        if outcome != "job":
            tty.line("NO PHOTO ARRIVED. RETURNING TO MENU.")
            return

        board.stop_printing = tty.stop.request
        board.start_printing(code)
        try:
            self.print_photo(tty, lines)
        except (PrintStopped, KeyboardInterrupt):
            board.finish(code, "stopped")
            raise
        finally:
            board.stop_printing = None
        board.finish(code, "done")

    def announce(self, tty: Teletype, board, code: str) -> None:
        relay = board is self.services.get("relay")
        url = board.public_url if relay else self.services.get("url", "")
        wifi = self.settings.get("wifi_name", "")
        if "localhost" in url.lower():
            tty.line("ON THE STATION COMPUTER, GO TO")
        elif not relay and wifi:
            tty.line(f"JOIN THE WI-FI NETWORK {wifi}, THEN ON YOUR PHONE GO TO")
        else:
            tty.line("ON YOUR PHONE, GO TO")
        tty.line(f"    {short_url(url)}")
        tty.line("CHOOSE A PHOTO, THEN ENTER THIS CODE AND PRESS SEND TO TELETYPE:")
        tty.newline()
        tty.line(f"    CODE  {' '.join(code)}")
        tty.newline()
        tty.line(f"WAITING UP TO {self.settings['wait_minutes']} MINUTES...")

    @staticmethod
    def wait(tty: Teletype, board, code: str) -> tuple[str, list[str]]:
        try:
            return board.wait(code, check=tty.check_stop)
        except (PrintStopped, KeyboardInterrupt):
            board.finish(code, "cancelled")
            raise

    def print_photo(self, tty: Teletype, lines: list[str]) -> None:
        seconds = print_codes(lines, self.config["printer"]["code"], tty.cr_fill) * CHAR_TIME
        tty.ring("received")
        tty.line(f"PHOTO RECEIVED. PRINTING, ABOUT {max(1, round(seconds / 60))} MIN.")
        tty.newline()
        tty.tear_top()
        tty.rule()
        tty.line(f"{self.config['station']['name']}  {stamp()}")
        tty.rule()
        tty.newline()
        for line in lines:
            tty.line(line)
        tty.newline()
        tty.rule()
        tty.line("PRINTED BY TELETYPE." if tty.tear_lines else "PRINTED BY TELETYPE. TEAR OFF ABOVE.")
        tty.tear(self.settings["feed_lines"])
        tty.ring("done")
