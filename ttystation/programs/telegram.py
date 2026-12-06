"""Visitor types a short message and the machine prints it as a telegram."""

from __future__ import annotations

import logging
from datetime import datetime

from ..telegram_form import Telegram, telegram_body, word_count
from ..terminal import Teletype
from .base import Program

__all__ = ["TelegramProgram", "telegram_body"]

log = logging.getLogger(__name__)


class TelegramProgram(Program):
    key = "T"
    title = "SEND A TELEGRAM"

    def run(self, tty: Teletype) -> None:
        # A visitor who walks away must not leave the station stuck here.
        timeout = self.settings.get("idle_timeout", 300)
        if self.from_a_phone(tty, timeout):
            return
        tty.line("TYPE EACH ANSWER ON ONE LINE, THEN CAR RET.")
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

        share = self.ask_share(tty, timeout)

        from ..telegrams import next_number, telegram_lines, type_telegram
        telegram = Telegram(to=to.strip(), body=telegram_body(message), sender=sender.strip(),
                            service=str(self.settings.get("service", "") or "").upper(),
                            number=next_number(self.config), filed=datetime.now())
        lines = telegram_lines(tty, self.config, telegram, style=self.settings.get("style"))
        slip = self.share(tty, telegram, lines) if share else None
        type_telegram(tty, self.config, telegram, lines=lines, slip=slip)
        tty.ring("done")

    def ask_share(self, tty: Teletype, timeout: float) -> bool:
        """Whether the visitor wants the telegram online too, to read on a
        phone with the delivery code typed under it (and to answer once)."""
        if not self.settings.get("share", True) or self.services.get("telex") is None:
            return False
        from ..telegrams import telex_number
        if not telex_number(self.config):
            return False
        answer = tty.read_line("SHARE IT ONLINE TOO, TO READ ON A PHONE? TYPE YES OR NO: ",
                               timeout=timeout)
        return bool(answer) and answer.strip().upper().startswith("Y")

    def share(self, tty: Teletype, telegram: Telegram, lines: list[str]) -> list[str] | None:
        """Keep the telegram at the exchange; the delivery slip to type under
        it, or None (it still prints, only without a code)."""
        from ..telegrams import delivery_slip
        from ..telex import TelexError
        from ..wordfilter import from_settings
        word_filter = from_settings(self.settings)
        if word_filter and word_filter.check(telegram.to, telegram.body, telegram.sender):
            tty.paragraph("THIS TELEGRAM HAS WORDS THAT ARE NOT SHARED ONLINE. IT PRINTS HERE "
                          "ONLY.")
            return None
        try:
            reply = self.services["telex"].share(lines, {
                "to": telegram.to, "text": telegram.body, "sender": telegram.sender,
                "number": telegram.number})
            code = str(reply["code"])
        except (TelexError, KeyError, TypeError) as exc:
            log.warning("telegram share: %s", exc)
            tty.paragraph("THE TELEGRAM OFFICE CANNOT BE REACHED NOW, SO THIS ONE PRINTS HERE "
                          "ONLY.")
            return None
        return delivery_slip(self.config, code, tty.width)

    def from_a_phone(self, tty: Teletype, timeout: float) -> bool:
        """How to send this machine a telegram from a phone or computer, if it
        takes them, and whether from anyone or only with a code printed here.
        True: the visitor is done here (a code was printed, or no answer)."""
        from ..telegrams import page_url, telex_number, web_access
        access = web_access(self.config)
        client = self.services.get("telex")
        if access == "off" or client is None:
            return False
        tty.paragraph(f"FROM A PHONE OR COMPUTER: GO TO {page_url(self.config)} AND SEND IT TO "
                      f"TELEX NUMBER {telex_number(self.config)}.")
        held = " THE OPERATOR READS THEM BEFORE THEY PRINT." if self.settings.get("hold") else ""
        if access == "open":
            tty.paragraph("THIS MACHINE TAKES TELEGRAMS FROM ANYONE ON THE INTERNET. THEY PRINT "
                          f"WHEN IT IS FREE.{held}")
            tty.newline()
            return False
        tty.paragraph(f"THIS MACHINE TAKES TELEGRAMS FROM THE INTERNET ONLY WITH A CODE PRINTED "
                      f"HERE.{held}")
        answer = tty.read_line("CAR RET TO WRITE ONE HERE, OR C FOR A CODE: ", timeout=timeout)
        if answer is None:
            tty.line("NO ANSWER. TELEGRAM CANCELLED.")
            return True
        if not answer.strip().startswith("C"):
            tty.newline()
            return False
        return self.print_code(tty, client)

    def print_code(self, tty: Teletype, client) -> bool:
        from ..telegrams import page_url, telex_number
        from ..telex import TelexError
        try:
            reply = client.telegram_code()
            code, minutes = str(reply["code"]), int(reply.get("minutes", 30))
        except (TelexError, KeyError, TypeError, ValueError) as exc:
            log.warning("telegram code: %s", exc)
            tty.paragraph("THE TELEGRAM OFFICE CANNOT BE REACHED NOW. PLEASE WRITE YOUR TELEGRAM "
                          "HERE INSTEAD.")
            tty.newline()
            return False
        tty.newline()
        tty.line("ON YOUR PHONE, GO TO")
        tty.line(f"    {page_url(self.config)}")
        tty.line(f"ENTER TELEX NUMBER {telex_number(self.config)} AND THIS CODE:")
        tty.newline()
        tty.line(f"    CODE  {' '.join(code)}")
        tty.newline()
        tty.paragraph(f"THE CODE IS GOOD FOR ONE TELEGRAM, FOR {minutes} MINUTES. IT PRINTS HERE "
                      "WHEN THE MACHINE IS FREE.")
        return True
