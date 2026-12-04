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
        to = tty.read_line("TO: ")
        message = tty.read_line("MESSAGE: ")
        sender = tty.read_line("FROM: ")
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
