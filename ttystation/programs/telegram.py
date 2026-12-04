"""Visitor types a short message and the machine prints it as a telegram."""

from __future__ import annotations

import re

from ..terminal import Teletype
from ..text import stamp
from .base import Program


def telegram_body(message: str) -> str:
    """Periods become STOP, as in a real telegram."""
    body = re.sub(r"\.(\s+|$)", " STOP ", message.strip())
    return re.sub(r" {2,}", " ", body).strip()


class TelegramProgram(Program):
    key = "T"
    title = "SEND A TELEGRAM"

    def run(self, tty: Teletype) -> None:
        tty.line("TYPE EACH ANSWER ON ONE LINE, THEN CAR RET.")
        # A visitor who walks away must not leave the station stuck here.
        timeout = self.settings.get("idle_timeout", 300)
        to = tty.read_line("TO: ", timeout=timeout)
        if to is None:
            tty.line("NO ANSWER. TELEGRAM CANCELLED.")
            return
        message = tty.read_line("MESSAGE: ", timeout=timeout)
        if message is None:
            tty.line("NO ANSWER. TELEGRAM CANCELLED.")
            return
        sender = tty.read_line("FROM: ", timeout=timeout)
        if not message:
            tty.line("NO MESSAGE. TELEGRAM CANCELLED.")
            return

        body = telegram_body(message)
        name = self.config["station"]["name"]
        tty.newline()
        tty.rule()
        tty.line(f"{name} TELEGRAM")
        tty.line(f"CK {len(body.split())}  {stamp()}")
        tty.newline()
        tty.line(f"TO  {to or 'WHOM IT MAY CONCERN'}")
        tty.newline()
        tty.paragraph(body)
        tty.newline()
        tty.line(f"FROM  {sender or 'A FRIEND'}")
        tty.rule()
