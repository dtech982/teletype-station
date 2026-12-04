"""Print your photo: the visitor converts a picture to characters on the web
page, pairs it with a code the Teletype prints, and the machine prints it.

The job board and page URL come from the station (see __main__); without the
web extra installed, the program says so and returns to the menu.
"""

from __future__ import annotations

from ..jobs import JobBoard, print_codes
from ..terminal import CHAR_TIME, PrintStopped, Teletype
from ..text import stamp
from .base import Program


class PhotoProgram(Program):
    key = "P"
    title = "PRINT YOUR PHOTO"

    def run(self, tty: Teletype) -> None:
        board: JobBoard | None = self.services.get("jobs")
        url: str = self.services.get("url", "")
        if board is None:
            tty.line("PHOTO PRINTING IS NOT SET UP ON THIS STATION. SORRY.")
            return

        minutes = self.settings["wait_minutes"]
        code = board.issue(minutes * 60)
        tty.line("ON THE COMPUTER, GO TO")
        tty.line(f"    {url.upper()}")
        tty.line("CHOOSE A PHOTO, THEN ENTER THIS CODE AND PRESS SEND TO TELETYPE:")
        tty.newline()
        tty.line(f"    CODE  {' '.join(code)}")
        tty.newline()
        tty.line(f"WAITING UP TO {minutes} MINUTES...")

        try:
            outcome, lines = board.wait(code, check=tty.check_stop)
        except (PrintStopped, KeyboardInterrupt):
            board.finish(code, "cancelled")
            raise
        if outcome == "cancelled":
            tty.line("CANCELLED FROM THE WEB PAGE. RETURNING TO MENU.")
            return
        if outcome == "expired":
            tty.line("NO PHOTO ARRIVED. RETURNING TO MENU.")
            return

        board.start_printing(code)
        board.stop_printing = tty.stop.request
        try:
            self.print_photo(tty, lines)
        except (PrintStopped, KeyboardInterrupt):
            board.finish(code, "stopped")
            raise
        finally:
            board.stop_printing = None
        board.finish(code, "done")

    def print_photo(self, tty: Teletype, lines: list[str]) -> None:
        seconds = print_codes(lines, self.config["printer"]["code"], tty.cr_fill) * CHAR_TIME
        tty.line(f"PHOTO RECEIVED. PRINTING, ABOUT {max(1, round(seconds / 60))} MIN.")
        tty.newline()
        tty.rule()
        tty.line(f"{self.config['station']['name']}  {stamp()}")
        tty.rule()
        tty.newline()
        for line in lines:
            tty.line(line)
        tty.newline()
        tty.rule()
        tty.line("PRINTED BY TELETYPE. TEAR OFF ABOVE.")
        tty.newline(self.settings["feed_lines"])
