"""TELEX: dial another Teletype station by its telex number and send it a
telex; this station's directory; directory enquiry; and a printed guide to
how telex works. The network itself is in ttystation/telex.py and exchange.py.
"""

from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime

from ..exchange import MAX_LINES, MAX_TEXT, normal_number
from ..telex import SIGNALS, TelexError, show_number
from ..terminal import BREAK_STOP, RETURN_STOP, PrintStopped, Teletype
from .base import Program

TIMEOUT = 300  # seconds without an answer before going back to the menu

GUIDE = [  # paragraphs; lines starting with two spaces print as they are
    "HOW THE TELEX NETWORK WORKS",
    "FROM THE 1930S TO THE 1990S, TELEX LINKED TELEPRINTERS AROUND THE WORLD. EACH MACHINE "
    "HAD A NUMBER: YOU DIALED IT, AND YOUR WORDS PRINTED ON THE FAR MACHINE, EVEN WITH NO "
    "ONE THERE. THIS STATION IS ON A TELEX NETWORK OF TELETYPES LIKE THIS ONE.",
    "NUMBERS: AN AREA CODE AND FOUR FIGURES, LIKE 910 4271. ON THE KEYBOARD, PRESS FIGS "
    "BEFORE FIGURES AND LTRS AFTER.",
    "ANSWERBACK: A MACHINE'S NUMBER AND NAME, SET INSIDE IT, LIKE 4271 MUSEUM SEA. WHEN YOU "
    "DIAL, THE FAR MACHINE'S ANSWERBACK PRINTS FIRST, SO YOU KNOW YOU HAVE THE RIGHT ONE. "
    "YOURS PRINTS AT THE END AS YOUR SIGNATURE.",
    "SIGNALS: WHEN A CALL CANNOT GO THROUGH, THE EXCHANGE ANSWERS IN CODE.",
    "  NP   NO SUCH NUMBER",
    "  NA   NOT ADMITTED: THE STATION TAKES NO TELEXES FROM YOURS",
    "  ABS  ABSENT: THE STATION IS CLOSED. YOUR TELEX WAITS FOR IT.",
    "ZCZC AND NNNN: THE START AND END OF EVERY TELEX. MACHINES THAT RELAYED MESSAGES ON "
    "PUNCHED TAPE LOOKED FOR THESE LETTERS, WHICH NO WORD CONTAINS.",
    "WRITING: TELEX WAS PAID BY THE MINUTE, SO OPERATORS WROTE SHORT: GA GO AHEAD, MOM WAIT "
    "A MOMENT, RPT REPEAT, PLS, TKS. WHEN YOUR TELEX HAS PRINTED, A DELIVERY NOTE PRINTS HERE.",
]


class TelexProgram(Program):
    key = "X"
    title = "SEND A TELEX"

    @property
    def client(self):
        return self.services.get("telex")

    @property
    def directory(self):
        return self.services.get("telex_directory")

    def run(self, tty: Teletype) -> None:
        if self.client is None:
            tty.paragraph("THIS STATION IS NOT ON THE TELEX NETWORK YET, SO NO TELEX CAN BE "
                          "SENT FROM HERE. ITS OPERATOR CAN JOIN IT IN SETTINGS, OR ON THE "
                          "COMPUTER WITH: TTYSTATION TELEX JOIN")
            answer = tty.read_line("H FOR HOW TELEX WORKS, OR CAR RET: ", timeout=TIMEOUT)
            if answer and answer.startswith("H"):
                self.guide(tty)
            return
        me = self.client
        tty.line(f"TELEX  {show_number(me.number)}  {me.answerback}".rstrip())
        tty.line("  S  SEND A TELEX")
        tty.line("  D  YOUR DIRECTORY")
        tty.line("  E  DIRECTORY ENQUIRY")
        tty.line("  H  HOW TELEX WORKS")
        answer = tty.read_line("CHOICE: ", timeout=TIMEOUT)
        if not answer:
            return
        choice = answer[0]
        if choice == "S":
            self.send(tty)
        elif choice == "D":
            self.show_directory(tty)
        elif choice == "E":
            self.enquiry(tty)
        elif choice == "H":
            self.guide(tty)
        else:
            tty.line("NOT UNDERSTOOD.")

    # Sending

    def ask_number(self, tty: Teletype, prompt: str) -> str | None:
        for _ in range(3):
            answer = tty.read_line(prompt, timeout=TIMEOUT)
            if not answer:
                return None
            number = normal_number(answer)
            if number:
                return number
            tty.line("A TELEX NUMBER IS 7 FIGURES, LIKE 910 4271.")
        return None

    def send(self, tty: Teletype, number: str | None = None) -> None:
        if number is None:
            number = self.ask_number(tty, "NUMBER TO DIAL: ")
            if number is None:
                tty.line("NO NUMBER. NOTHING SENT.")
                return
        if number == self.client.number:
            tty.line("THAT IS THIS STATION'S OWN NUMBER.")
            return
        try:
            far = self.client.dial(number)
        except TelexError as exc:
            tty.paragraph(self.trouble(exc))
            return
        if self.signal(tty, far):
            return
        tty.line(far["answerback"])  # the far machine's answerback: the right station?
        if far["state"] == "absent":
            tty.line("ABS  THAT STATION IS CLOSED NOW. YOUR TELEX WILL WAIT FOR IT.")
        elif far["state"] == "offline":
            tty.paragraph("THAT STATION IS OFF LINE. YOUR TELEX WILL WAIT FOR IT, UP TO 7 DAYS.")
        tty.paragraph("TYPE YOUR TELEX. CAR RET ENDS A LINE; CAR RET ON AN EMPTY LINE SENDS IT.")
        lines: list[str] = []
        while len(lines) < MAX_LINES and sum(len(x) + 1 for x in lines) < MAX_TEXT:
            line = tty.read_line("", timeout=TIMEOUT)
            if line is None:
                tty.line("NO ANSWER. TELEX CANCELLED.")
                return
            if not line:
                break
            lines.append(line)
        if not lines:
            tty.line("NOTHING TYPED. TELEX CANCELLED.")
            return
        tty.line(self.client.answerback)  # our answerback, as the signature
        try:
            sent = self.client.send(number, "\n".join(lines))
        except TelexError as exc:
            tty.paragraph(self.trouble(exc) + " THE TELEX WAS NOT SENT.")
            return
        if self.signal(tty, sent):
            return
        if self.directory is not None:
            self.directory.met(number, sent["answerback"])
        where = {"online": "IT IS PRINTING THERE NOW.",
                 "absent": "IT WILL PRINT THERE WHEN THE STATION OPENS.",
                 "offline": "IT WILL PRINT THERE WHEN THE STATION IS BACK ON LINE."}[sent["state"]]
        tty.paragraph(f"SENT AS TELEX {sent['number']:04d}. {where} A DELIVERY NOTE WILL PRINT "
                      "HERE WHEN IT HAS PRINTED.")

    @staticmethod
    def signal(tty: Teletype, reply: dict) -> bool:
        """Print a service signal, if the exchange gave one."""
        code = reply.get("signal")
        if code:
            tty.line(f"{code}  {SIGNALS.get(code, '')}".rstrip())
        return bool(code)

    @staticmethod
    def trouble(exc: TelexError) -> str:
        if exc.status is None:
            return "THE TELEX EXCHANGE CANNOT BE REACHED NOW. PLEASE TRY AGAIN LATER."
        return str(exc).upper()

    # The directory

    def show_directory(self, tty: Teletype) -> None:
        """The directory, to read and dial from. Notes and removals are in
        SETTINGS, behind the operator code."""
        if not print_directory(tty, self.directory, self.client):
            return
        number = self.ask_number(tty, "NUMBER TO DIAL, OR CAR RET: ")
        if number:
            self.send(tty, number)

    def enquiry(self, tty: Teletype) -> None:
        query = tty.read_line("NAME OR PLACE TO LOOK FOR: ", timeout=TIMEOUT)
        if not query:
            return
        try:
            found = self.client.enquiry(query)
        except TelexError as exc:
            tty.paragraph(self.trouble(exc))
            return
        if not found:
            tty.line("NO LISTED STATION MATCHES.")
            return
        for s in found:
            place = f", {s['place']}" if s["place"] else ""
            tty.line(f"{show_number(s['number'])}  {s['name']}{place}{state_word(s['state'])}"[: tty.width])
        number = self.ask_number(tty, "NUMBER TO DIAL, OR CAR RET: ")
        if number:
            self.send(tty, number)

    # The guide

    def guide(self, tty: Teletype) -> None:
        try:
            with tty.stop_on_return() if not tty.stop_on_break else nullcontext():
                for i, text in enumerate(GUIDE):
                    if text.startswith("  "):  # a table row
                        tty.line(text)
                        continue
                    if i:
                        tty.newline()
                    tty.paragraph(text)
                tty.newline()
        except PrintStopped as stop:
            if stop.reason not in (BREAK_STOP, RETURN_STOP):
                raise
            tty.recover("--- GUIDE STOPPED ---")


def print_directory(tty: Teletype, directory, client) -> bool:
    """Print this station's directory, with current answerbacks and who is on
    line. False if it is empty."""
    entries = directory.listing() if directory is not None else []
    if not entries:
        tty.paragraph("THE DIRECTORY IS EMPTY. STATIONS THIS ONE SENDS TO OR HEARS FROM ARE "
                      "ADDED BY THEMSELVES.")
        return False
    states = {}
    if client is not None:
        try:
            states = client.status([n for n, _ in entries])
            directory.update(states)
            entries = directory.listing()
        except TelexError:
            pass  # print what this station knows
    tty.line(f"DIRECTORY  {len(entries)} STATION{'S' if len(entries) != 1 else ''}")
    for number, entry in entries:
        line = directory_line(number, entry, states.get(number), tty.width)
        tty.line(line)
        if entry.get("note") and f"({entry['note']})" not in line:  # no room beside it
            tty.line(f"          ({entry['note']})"[: tty.width])
    tty.newline()
    return True


def state_word(state: str | None) -> str:
    return {"online": "  ON LINE", "absent": "  ABS"}.get(state or "", "")


def directory_line(number: str, entry: dict, status: dict | None, width: int = 999) -> str:
    """'910 4271  4271 MUSEUM SEA        DEC 5  ON LINE  (AUNT RUTH)'; the note
    is left off if it does not fit (it then goes on a line of its own)."""
    when = datetime.fromtimestamp(entry["last"]) if entry.get("last") else None
    last = f"{when:%b} {when.day}".upper() if when else ""
    line = f"{show_number(number)}  {entry.get('answerback', ''):<20}  {last:<6}" \
           f"{state_word(status['state'] if status else None)}".rstrip()
    with_note = f"{line}  ({entry['note']})" if entry.get("note") else line
    return with_note if len(with_note) <= width else line
