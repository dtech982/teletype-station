"""Visitor types a short message and the machine prints it as a telegram."""

from __future__ import annotations

from datetime import datetime

from ..telegram_form import Telegram, telegram_body, word_count
from ..terminal import Teletype
from .base import Program

__all__ = ["TelegramProgram", "telegram_body"]


class TelegramProgram(Program):
    key = "T"
    title = "SEND A TELEGRAM"

    def run(self, tty: Teletype) -> None:
        tty.line("TYPE EACH ANSWER ON ONE LINE, THEN CAR RET.")
        # A visitor who walks away must not leave the station stuck here.
        timeout = self.settings.get("idle_timeout", 300)
        limit = int(self.settings.get("max_words", 50) or 0)
        to = tty.read_line("TO: ", timeout=timeout)
        if to is None:
            tty.line("NO ANSWER. TELEGRAM CANCELLED.")
            return
        while True:
            message = tty.read_line("MESSAGE: ", timeout=timeout)
            if message is None:
                tty.line("NO ANSWER. TELEGRAM CANCELLED.")
                return
            if not message.strip():
                tty.line("NO MESSAGE. TELEGRAM CANCELLED.")
                return
            words = word_count(telegram_body(message))
            if not limit or words <= limit:
                break
            tty.line(f"THAT IS {words} WORDS. UP TO {limit}, PLEASE. TYPE IT AGAIN, SHORTER.")
        sender = tty.read_line("FROM: ", timeout=timeout) or ""

        from ..telegrams import next_number, type_telegram
        telegram = Telegram(to=to.strip(), body=telegram_body(message), sender=sender.strip(),
                            service=str(self.settings.get("service", "") or "").upper(),
                            number=next_number(self.config), filed=datetime.now())
        type_telegram(tty, self.config, telegram, style=self.settings.get("style"))
        tty.ring("done")
