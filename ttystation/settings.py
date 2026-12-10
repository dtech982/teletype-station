"""SETTINGS: the operator's menu at the Teletype, behind the operator code.

Typed at the main menu (an operator command, not shown on the menu). It opens
only with the operator code, and only if one is set: the code itself can be
set or changed on the computer alone (station.operator_code in config.toml,
or `ttystation setup`), never from the Teletype.

Everything set here is saved to config.toml and takes effect at once, so a
station without a screen or keyboard (a Raspberry Pi, say) can be run from its
Teletype alone.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from pathlib import Path

from .exchange import (AREAS, MAX_ANSWERBACK, MAX_FIELD, clean_answerback, clean_text,
                       default_answerback, normal_number)
from .programs.telex import print_directory
from .telex import (Directory, Mailroom, Received, TelexClient, TelexError, exchange_url,
                    print_telex, profile_settings, show_number)
from .terminal import PrintStopped
from .text import stamp
from .tomledit import update_toml

log = logging.getLogger(__name__)

TIMEOUT = 120  # seconds without an answer before leaving settings
ACCEPT_WORDS = {"open": "OPEN", "known": "KNOWN STATIONS ONLY", "approved": "APPROVED LIST ONLY"}


def quiet_hours_text(text: str) -> str | None:
    """'22:00-07:00', '2200-0700', '22-7' -> '22:00-07:00'; 'NONE' -> ''; None if not understood."""
    text = text.strip().upper()
    if text in ("", "NONE", "NO", "OFF"):
        return ""
    found = re.fullmatch(r"(\d{1,2})(?::?(\d{2}))?\s*-\s*(\d{1,2})(?::?(\d{2}))?", text)
    if not found:
        return None
    h1, m1, h2, m2 = (int(x or 0) for x in found.groups())
    if h1 > 23 or h2 > 23 or m1 > 59 or m2 > 59 or (h1, m1) == (h2, m2):
        return None
    return f"{h1:02d}:{m1:02d}-{h2:02d}:{m2:02d}"


class SettingsMenu:
    def __init__(self, station):
        self.station = station
        self.tty = station.tty
        self.config = station.config

    def ask(self, prompt: str) -> str | None:
        return self.tty.read_line(prompt, timeout=TIMEOUT)

    def run(self) -> None:
        from .settings_editor import (AllSettings, Machine, NewsWires, ProgramsAndMenu, Screens,
                                      WeatherPlace, print_log)
        tty = self.tty
        photo = any(getattr(p, "name", "") == "photo" for p in self.station.programs)
        screens = {"T": lambda: TelexSettings(self).run(), "S": lambda: AllSettings(self).run(),
                   "P": lambda: ProgramsAndMenu(self).run(), "W": lambda: WeatherPlace(self).run(),
                   "N": lambda: NewsWires(self).run(), "M": lambda: Machine(self).run(),
                   "G": lambda: print_log(Screens(self)), "U": self.station.update_software,
                   "C": self.station.doctor, "R": lambda: self.restart(Screens(self))}
        if photo:
            screens["L"] = self.station.long_photo
        tty.line("TYPE MENU AT ANY QUESTION TO LEAVE SETTINGS FOR THE MAIN MENU.")
        while True:
            tty.newline()
            tty.line("SETTINGS")
            tty.line("  T  TELEX")
            tty.line("  S  ALL SETTINGS, SECTION BY SECTION")
            tty.line("  P  PROGRAMS AND MENU")
            tty.line("  W  WEATHER PLACE")
            tty.line("  N  NEWS WIRES")
            tty.line("  M  MACHINE: PORT, CALIBRATION, LINE TESTS")
            tty.line("  G  LOG: THE LATEST ENTRIES")
            tty.line("  U  UPDATE THE SOFTWARE")
            tty.line("  C  STATION CHECK")
            if photo:
                tty.line("  L  LONG PHOTO PRINT")
            tty.line("  R  RESTART THE STATION")
            choice = (self.ask("CHOICE, OR CAR RET TO LEAVE SETTINGS: ") or "")[:1]
            if not choice:
                tty.line("LEFT SETTINGS.")
                return
            action = screens.get(choice)
            if action is None:
                tty.line("NOT UNDERSTOOD.")
                continue
            action()

    def restart(self, screens) -> None:
        import os
        from .update import SUPERVISED
        if os.environ.get(SUPERVISED):
            self.tty.line("THE STATION RUNS AS A SERVICE AND STARTS AGAIN BY ITSELF.")
        if screens.yes("RESTART THE STATION NOW?"):
            screens.restart()

    def save(self, updates: dict[tuple[str, str], object]) -> bool:
        """Change settings now, and in their file so they last: config.toml,
        or calibration.toml for what calibration measured (it is read on top
        of config.toml, so a change made only in config.toml would not hold)."""
        for (section, key), value in updates.items():
            self.config[section][key] = value
        path = (self.config.get("runtime") or {}).get("config_path")
        if not path:
            self.tty.paragraph("THIS STATION HAS NO SETTINGS FILE, SO THE CHANGE LASTS ONLY UNTIL "
                               "IT RESTARTS. RUN SETUP ON THE COMPUTER.")
            return False
        path = Path(path)
        from .calibration import calibration_path
        cal = calibration_path(self.config, path)
        measured: dict = {}
        if cal.is_file():
            import tomllib
            try:
                measured = tomllib.loads(cal.read_text())
            except (OSError, ValueError):
                measured = {}
        in_cal = {k: v for k, v in updates.items() if k[1] in measured.get(k[0], {})}
        in_config = {k: v for k, v in updates.items() if k not in in_cal}
        try:
            if in_config:
                path.write_text(update_toml(path.read_text(), in_config))
            if in_cal:
                cal.write_text(update_toml(cal.read_text(), in_cal))
        except (OSError, ValueError) as exc:
            log.error("could not save settings: %s", exc)
            self.tty.paragraph("THE CHANGE COULD NOT BE SAVED, SO IT LASTS ONLY UNTIL THE STATION "
                               "RESTARTS.")
            return False
        log.info("settings changed at the Teletype: %s", ", ".join(f"{s}.{k}" for s, k in updates))
        return True

    def save_feeds(self, feeds: list[dict]) -> bool:
        """The news wires: [[news.feeds]] tables in config.toml."""
        from .tomledit import replace_array_tables
        self.config["news"]["feeds"] = feeds
        path = (self.config.get("runtime") or {}).get("config_path")
        if not path:
            return False
        try:
            path = Path(path)
            path.write_text(replace_array_tables(path.read_text(), "news.feeds", feeds))
        except (OSError, ValueError) as exc:
            log.error("could not save the news wires: %s", exc)
            self.tty.paragraph("THE WIRES COULD NOT BE SAVED, SO THE CHANGE LASTS ONLY UNTIL THE "
                               "STATION RESTARTS.")
            return False
        log.info("news wires changed at the Teletype")
        return True


class TelexSettings:
    def __init__(self, menu: SettingsMenu):
        self.menu = menu
        self.station = menu.station
        self.tty = menu.tty
        self.config = menu.config
        self.t = self.config["telex"]

    @property
    def client(self) -> TelexClient | None:
        return self.station.services.get("telex")

    @property
    def directory(self) -> Directory:
        services = self.station.services
        if "telex_directory" not in services:
            services["telex_directory"] = Directory.for_config(self.config)
        return services["telex_directory"]

    @property
    def received(self) -> Received:
        services = self.station.services
        if "telex_received" not in services:
            services["telex_received"] = Received.for_config(self.config)
        return services["telex_received"]

    @property
    def held(self):
        from .telegrams import Held
        services = self.station.services
        if "telegrams_held" not in services:
            services["telegrams_held"] = Held.for_config(self.config)
        return services["telegrams_held"]

    def joined(self) -> bool:
        return bool(normal_number(self.t["number"]) and self.t["key"])

    def ask(self, prompt: str) -> str | None:
        return self.menu.ask(prompt)

    def run(self) -> None:
        tty, t = self.tty, self.t
        actions = {"J": self.join, "W": self.who_may_send, "P": lambda: self.edit_list("approved"),
                   "B": lambda: self.edit_list("block"), "E": self.listing, "Q": self.quiet_hours,
                   "A": self.identity, "D": self.edit_directory, "O": self.on_off, "S": self.status,
                   "R": self.reprint, "X": self.leave_network,
                   "G": lambda: WebTelegrams(self).run()}
        while True:
            tty.newline()
            if self.joined():
                tty.line(f"TELEX SETTINGS  {show_number(normal_number(t['number']))}  {t['answerback']}")
            else:
                tty.line("TELEX SETTINGS  NOT ON THE NETWORK")
                tty.line("  J  JOIN THE NETWORK")
            tty.line(f"  W  WHO MAY SEND: {ACCEPT_WORDS.get(t['accept'], 'OPEN')}")
            tty.line(f"  P  APPROVED LIST: {len(t['approved'])}")
            tty.line(f"  B  BLOCK LIST: {len(t['block'])}")
            tty.line(f"  E  LISTED FOR DIRECTORY ENQUIRY: {'YES' if t['listed'] else 'NO'}")
            tty.line(f"  Q  QUIET HOURS: {t['quiet_hours'] or 'NONE'}")
            if self.joined():
                tty.line("  A  ANSWERBACK, NAME AND PLACE")
            tty.line("  D  DIRECTORY NOTES AND REMOVALS")
            tty.line(f"  O  TELEX AT THIS STATION: {'ON' if t['enabled'] else 'OFF'}")
            if self.joined():
                tty.line("  S  STATUS AT THE EXCHANGE")
            copies = len(self.received.items())
            if self.joined() or copies:
                tty.line(f"  R  REPRINT RECEIVED TELEXES ({copies})")
            if self.joined():
                from .exchange import telegram_access
                access = telegram_access(self.config["telegram"]["web"])
                waiting = len(self.held.items())
                tty.line(f"  G  WEB TELEGRAMS: {WEB_WORDS[access]}"
                         + (f", {waiting} WAITING" if waiting else ""))
                tty.line("  X  LEAVE THE TELEX NETWORK")
            choice = (self.ask("CHOICE, OR CAR RET TO GO BACK: ") or "")[:1]
            if not choice:
                return
            action = actions.get(choice)
            if action is None or (choice == "J" and self.joined()) or \
                    (choice in "ASXG" and not self.joined()):
                tty.line("NOT UNDERSTOOD.")
                continue
            action()

    def reprint(self) -> None:
        """Print again a telex received here: the operator's copies."""
        tty = self.tty
        while True:
            copies = self.received.items()
            keep, days = self.t["keep"], self.t["keep_days"]
            tty.newline()
            if keep:
                tty.line(f"RECEIVED TELEXES KEPT HERE: {len(copies)} (THE LAST {keep}, UP TO {days} DAYS)")
            else:
                tty.line("NO COPIES OF RECEIVED TELEXES ARE KEPT (K CHANGES THAT).")
            for n, item in enumerate(copies, 1):
                when = stamp(datetime.fromtimestamp(item["printed_here"]))
                tty.line(f"{n:>3}  {when}  {show_number(item['from'])}  "
                         f"{item.get('from_answerback', '')}"[: tty.width].rstrip())
            options = "NUMBER TO REPRINT, A FOR ALL, " if copies else ""
            options += "K HOW MANY ARE KEPT, " + ("C CLEAR THEM, " if copies else "")
            answer = (self.ask(f"{options}OR CAR RET: ") or "").replace(" ", "")
            if not answer:
                return
            chosen = ([copies[int(answer) - 1]] if answer.isdigit() and 1 <= int(answer) <= len(copies)
                      else list(reversed(copies)) if answer == "A" else [])  # all: oldest first
            if chosen:
                try:
                    for item in chosen:
                        self.print_copy(item)
                except PrintStopped:  # BREAK stops the reprint, not SETTINGS
                    tty.recover("--- REPRINT STOPPED ---")
            elif answer == "K":
                self.keeping()
            elif answer == "C" and copies:
                if (self.ask(f"CLEAR ALL {len(copies)} COPIES? THEY CANNOT BE PRINTED AGAIN. "
                             "TYPE YES OR NO: ") or "").startswith("Y"):
                    self.received.clear()
                    tty.line("CLEARED.")
                else:
                    tty.line("NOTHING CHANGED.")
            else:
                tty.line("NOT UNDERSTOOD.")

    def print_copy(self, item: dict) -> None:
        tty = self.tty
        tty.start_line()
        tty.newline()
        print_telex(tty, item, self.t["answerback"], copy_printed=item["printed_here"])

    def keeping(self) -> None:
        tty = self.tty
        keep = (self.ask(f"HOW MANY TO KEEP, 0 TO 200 (0 KEEPS NONE), NOW {self.t['keep']}: ") or "").strip()
        days = (self.ask(f"FOR HOW MANY DAYS, 1 TO 365, NOW {self.t['keep_days']}: ") or "").strip()
        updates: dict = {}
        if keep:
            if not keep.isdigit() or not 0 <= int(keep) <= 200:
                tty.line("THE NUMBER TO KEEP IS 0 TO 200. NOTHING CHANGED.")
                return
            updates[("telex", "keep")] = int(keep)
        if days:
            if not days.isdigit() or not 1 <= int(days) <= 365:
                tty.line("THE DAYS ARE 1 TO 365. NOTHING CHANGED.")
                return
            updates[("telex", "keep_days")] = int(days)
        if not updates:
            tty.line("NOTHING CHANGED.")
            return
        self.menu.save(updates)
        self.received.items()  # fewer kept: the extra copies go now
        tty.line("SAVED.")

    def leave_network(self) -> None:
        """Take this station off the network, with its own key. Other stations
        are removed only by the exchange's owner, on the computer."""
        tty = self.tty
        number = show_number(normal_number(self.t["number"]))
        tty.paragraph(f"THIS TAKES {number} OFF THE TELEX NETWORK FOR GOOD. THE NUMBER IS RETIRED: "
                      "NO STATION CAN HAVE IT AGAIN, THIS ONE INCLUDED. TELEXES WAITING FOR IT "
                      "ARE LOST. THE STATION CAN JOIN AGAIN WITH A NEW NUMBER (J).")
        typed = normal_number(self.ask(f"TO LEAVE, TYPE THE NUMBER, {number}: ") or "")
        if typed != normal_number(self.t["number"]):
            tty.line("NOT THE SAME NUMBER. NOTHING CHANGED.")
            return
        client = self.client or TelexClient.from_config({**self.config,
                                                         "telex": {**self.t, "enabled": True}})
        try:
            client.leave()
        except TelexError as exc:
            if exc.status != 401:  # 401: the exchange no longer knows it, so it is gone already
                tty.paragraph(f"STILL ON THE NETWORK: {str(exc).upper()}")
                return
        log.warning("telex station %s left the network at the Teletype", number)
        tty.line(f"{number} HAS LEFT THE NETWORK.")
        self.leave()

    def leave(self) -> None:
        """This station's number is gone from the exchange: forget it here too,
        so the station stops calling the exchange with it and can join again."""
        self.menu.save({("telex", "number"): "", ("telex", "key"): "", ("telex", "answerback"): ""})
        self.switch(False)
        self.tty.line("THIS STATION IS OFF THE TELEX NETWORK.")

    # Applying changes

    def changed(self, updates: dict[tuple[str, str], object]) -> None:
        """Save [telex] settings, and tell the mailroom and the exchange."""
        self.menu.save(updates)
        mail = self.station.mail
        if mail is not None:
            mail.reload()
        if self.client is not None:
            try:
                self.client.profile(profile_settings(self.config))
            except TelexError as exc:
                log.warning("telex: settings not sent yet: %s", exc)
                self.tty.paragraph("SAVED HERE. THE EXCHANGE CANNOT BE REACHED NOW; IT WILL BE "
                                   "TOLD WHEN IT CAN.")
                return
        self.tty.line("SAVED.")

    def switch(self, on: bool) -> None:
        """Start or stop telex at this station, without a restart."""
        station, services = self.station, self.station.services
        if station.mail is not None:
            station.remove_lookup(station.mail)
            station.mail = None
        services.pop("telex", None)
        client = TelexClient.from_config(self.config) if on else None
        if client is not None:
            services["telex"] = client
            station.mail = Mailroom(self.config, client, self.directory, received=self.received,
                                    held=self.held)
            station.add_lookup(station.mail)
        station.set_program("telex", bool(self.t["enabled"]))   # on the menu, joined or not
        own = self.config["station"]["answerback"]
        self.tty.answerback = own or (self.t["answerback"] if client else "") or \
            self.config["station"]["name"]

    # The settings

    def join(self) -> None:
        tty = self.tty
        tty.line("TELEX AREA CODES:")
        for code, region in AREAS.items():
            tty.line(f"  {code}  {region}")
        area = (self.ask("AREA CODE FOR THIS STATION: ") or "").replace(" ", "")
        if area not in AREAS:
            tty.line("NO SUCH AREA CODE. NOTHING CHANGED.")
            return
        name_now = self.t["name"] or self.config["station"]["name"]
        place_now = self.t["place"] or self.config["weather"]["place"]
        name = self.ask_field(f"NAME FOR DIRECTORY ENQUIRY (UP TO {MAX_FIELD}), "
                              f"OR CAR RET FOR {name_now}: ", MAX_FIELD)
        if name is None:
            return
        place = self.ask_field(f"PLACE (UP TO {MAX_FIELD}), OR CAR RET FOR "
                               f"{place_now or 'NONE'}: ", MAX_FIELD)
        if place is None:
            return
        profile = {**profile_settings(self.config), "name": name or name_now,
                   "place": place or place_now, "answerback": ""}
        tty.line("ASKING THE EXCHANGE FOR A NUMBER...")
        try:
            record = TelexClient(exchange_url(self.config)).join(area, profile)
        except TelexError as exc:
            tty.paragraph(f"COULD NOT JOIN: {str(exc).upper()}")
            return
        number = show_number(record["number"])
        updates = {("telex", "number"): number, ("telex", "key"): record["key"],
                   ("telex", "answerback"): record["answerback"], ("telex", "enabled"): True}
        if name:
            updates[("telex", "name")] = clean_text(name, 40)
        if place:
            updates[("telex", "place")] = clean_text(place, 40)
        self.menu.save(updates)
        self.switch(True)
        tty.paragraph(f"THIS STATION IS NOW TELEX {number}, ANSWERBACK {record['answerback']}. "
                      "TELEX IS ON THE MENU.")
        tty.ring("done")

    def who_may_send(self) -> None:
        tty = self.tty
        tty.line("WHO MAY SEND TELEXES TO THIS STATION:")
        tty.line("  O  ANYONE (2 A DAY FROM STATIONS NOT WRITTEN TO)")
        tty.line("  K  ONLY STATIONS THIS ONE HAS WRITTEN TO, AND THE APPROVED LIST")
        tty.line("  A  ONLY THE APPROVED LIST")
        choice = (self.ask("CHOICE: ") or "")[:1]
        accept = {"O": "open", "K": "known", "A": "approved"}.get(choice)
        if accept is None:
            tty.line("NOTHING CHANGED.")
            return
        self.changed({("telex", "accept"): accept})

    def answerback_of(self, number: str) -> str | None:
        """The station's answerback, '' if it cannot be checked now, None if
        there is no such station."""
        known = self.directory.entries.get(number, {}).get("answerback", "")
        if self.client is None:
            return known
        try:
            found = self.client.status([number])
        except TelexError:
            return known
        return found[number]["answerback"] if number in found else None

    def edit_list(self, field: str) -> None:
        tty = self.tty
        other = "block" if field == "approved" else "approved"
        title = "APPROVED LIST" if field == "approved" else "BLOCK LIST"
        while True:
            numbers = [n for n in (normal_number(x) for x in self.t[field]) if n]
            tty.newline()
            tty.line(f"{title}  {len(numbers)}")
            for n in numbers:
                answerback = self.directory.entries.get(n, {}).get("answerback", "")
                tty.line(f"  {show_number(n)}  {answerback}".rstrip())
            last = self.station.mail.last_sender if self.station.mail is not None else None
            options = "A ADD  R REMOVE"
            if field == "block" and last:
                options += "  L BLOCK THE LAST SENDER"
            choice = (self.ask(f"{options}, OR CAR RET: ") or "")[:1]
            if not choice:
                return
            if choice == "L" and field == "block" and last:
                number = last[0]
                tty.line(f"LAST SENDER: {show_number(number)}  {last[1]}")
            elif choice in "AR":
                number = normal_number(self.ask("NUMBER: ") or "")
                if number is None:
                    tty.line("A TELEX NUMBER IS 7 FIGURES, LIKE 910 4271.")
                    continue
            else:
                tty.line("NOT UNDERSTOOD.")
                continue
            if choice == "R":
                if number not in numbers:
                    tty.line("THAT NUMBER IS NOT ON THE LIST.")
                    continue
                numbers.remove(number)
                self.changed({("telex", field): [show_number(n) for n in numbers]})
                continue
            if number == normal_number(self.t["number"]):
                tty.line("THAT IS THIS STATION'S OWN NUMBER.")
                continue
            if choice == "A":
                answerback = self.answerback_of(number)
                if answerback is None:
                    tty.line("NP  NO SUCH NUMBER. NOTHING CHANGED.")
                    continue
                if answerback:
                    tty.line(answerback)  # so the operator can see it is the right station
            if number not in numbers:
                numbers.append(number)
            others = [n for n in (normal_number(x) for x in self.t[other]) if n and n != number]
            self.changed({("telex", field): [show_number(n) for n in numbers],
                          ("telex", other): [show_number(n) for n in others]})

    def listing(self) -> None:
        answer = (self.ask("LISTED FOR DIRECTORY ENQUIRY? TYPE YES OR NO: ") or "")[:1]
        if answer not in ("Y", "N"):
            self.tty.line("NOTHING CHANGED.")
            return
        self.changed({("telex", "listed"): answer == "Y"})

    def quiet_hours(self) -> None:
        self.tty.paragraph("DURING QUIET HOURS TELEXES WAIT, AND CALLERS ARE TOLD ABS (ABSENT).")
        answer = self.ask("QUIET HOURS, LIKE 22:00-07:00, OR NONE: ")
        if answer is None:
            return
        hours = quiet_hours_text(answer)
        if hours is None:
            self.tty.line("NOT UNDERSTOOD. NOTHING CHANGED.")
            return
        self.changed({("telex", "quiet_hours"): hours})

    def ask_field(self, prompt: str, limit: int, figures: str = "") -> str | None:
        """One name, place or answerback: what will be kept, "" to keep the old
        one, None to give up. Too long is refused and asked again, never cut
        short without a word. An answerback always starts with the figures."""
        while True:
            answer = self.ask(prompt)
            if not answer:
                return answer
            text = clean_text(answer, 10_000)
            if not text:
                self.tty.line("NOTHING PRINTABLE IN THAT. TRY AGAIN, OR CAR RET TO KEEP IT.")
                continue
            if figures and not text.startswith(figures + " ") and text != figures:
                text = f"{figures} {text}"
            if len(text) <= limit:
                return text
            extra = f" WITH THE FIGURES ({text})" if figures else ""
            self.tty.paragraph(f"THAT IS {len(text)} CHARACTERS{extra}; THE MOST IS {limit}. "
                               "TRY A SHORTER ONE, OR CAR RET TO KEEP IT.")

    def identity(self) -> None:
        tty, t = self.tty, self.t
        number = normal_number(t["number"])
        figures = number[3:]
        name_now = t["name"] or self.config["station"]["name"]
        place_now = t["place"] or self.config["weather"]["place"]
        tty.line(f"ANSWERBACK  {t['answerback']}")
        tty.line(f"NAME        {name_now}")
        tty.line(f"PLACE       {place_now or 'NONE'}")
        tty.line("TYPE A NEW ONE, OR CAR RET TO KEEP EACH.")
        answerback = self.ask_field(f"ANSWERBACK (UP TO {MAX_ANSWERBACK} WITH THE FIGURES, "
                                    f"STARTING {figures}): ", MAX_ANSWERBACK, figures)
        if answerback is None:
            return
        name = self.ask_field(f"NAME (UP TO {MAX_FIELD}): ", MAX_FIELD)
        if name is None:
            return
        place = self.ask_field(f"PLACE (UP TO {MAX_FIELD}): ", MAX_FIELD)
        if place is None:
            return
        if not answerback and (name or place):
            # The answerback was made from the old name: offer one from the new.
            fresh = default_answerback(number, name or name_now, place or place_now)
            if fresh != t["answerback"] and (self.ask(
                    f"ANSWERBACK FROM THE NEW NAME: {fresh}? TYPE YES OR NO: ") or "").startswith("Y"):
                answerback = fresh
        updates = {}
        if answerback:
            updates[("telex", "answerback")] = clean_answerback(answerback, number)
        if name:
            updates[("telex", "name")] = name
        if place:
            updates[("telex", "place")] = place
        if not updates:
            tty.line("NOTHING CHANGED.")
            return
        self.changed(updates)
        if self.client is not None:
            self.client.answerback = t["answerback"]
        if not self.config["station"]["answerback"]:
            tty.answerback = t["answerback"]  # WRU answers with the new one
        tty.line(f"ANSWERBACK NOW {t['answerback']}")

    def edit_directory(self) -> None:
        tty = self.tty
        if not print_directory(tty, self.directory, self.client):
            return
        choice = (self.ask("N NOTE  R REMOVE, OR CAR RET: ") or "")[:1]
        if choice not in ("N", "R"):
            return
        number = normal_number(self.ask("NUMBER: ") or "")
        if number is None or number not in self.directory.entries:
            tty.line("THAT NUMBER IS NOT IN THE DIRECTORY.")
            return
        if choice == "N":
            note = self.ask("NOTE, SEEN ONLY IN THIS DIRECTORY (CAR RET CLEARS IT): ")
            if note is None:
                return
            self.directory.note(number, clean_text(note, 30))
            tty.line("NOTE SAVED.")
        else:
            self.directory.remove(number)
            tty.line("REMOVED.")

    def on_off(self) -> None:
        on = not self.t["enabled"]
        if on and not self.joined():
            self.menu.save({("telex", "enabled"): True})
            self.station.set_program("telex", True)
            self.tty.paragraph("TELEX IS ON THE MENU. JOIN THE NETWORK (J) TO SEND AND RECEIVE.")
            return
        self.menu.save({("telex", "enabled"): on})
        self.switch(on)
        self.tty.paragraph("TELEX IS ON: IT IS ON THE MENU, AND TELEXES PRINT HERE." if on else
                           "TELEX IS OFF: IT IS OFF THE MENU, AND TELEXES WAIT AT THE EXCHANGE "
                           "(UP TO 7 DAYS).")

    def status(self) -> None:
        tty = self.tty
        client = self.client or TelexClient.from_config({**self.config,
                                                         "telex": {**self.t, "enabled": True}})
        try:
            me = client.whoami()
        except TelexError as exc:
            tty.paragraph(f"THE EXCHANGE DID NOT ANSWER: {str(exc).upper()}")
            return
        tty.line(f"TELEX {show_number(me['number'])}  {me['answerback']}")
        tty.line(f"NAME {me['name']}, PLACE {me['place'] or 'NONE'}")
        tty.line(f"{'LISTED' if me['listed'] else 'NOT LISTED'}; WHO MAY SEND: "
                 f"{ACCEPT_WORDS.get(me['accept'], me['accept'].upper())}")
        tty.line(f"APPROVED {len(me['approved'])}, BLOCKED {len(me['block'])}")
        problem = self.station.mail.problem if self.station.mail is not None else ""
        if problem:
            tty.paragraph(f"LAST PROBLEM: {problem.upper()}")


WEB_WORDS = {"off": "OFF", "code": "WITH A CODE PRINTED HERE", "open": "FROM ANYONE"}


class WebTelegrams:
    """Telegrams sent to this station from the web page, by its telex number."""

    def __init__(self, telex: TelexSettings):
        self.telex = telex
        self.tty = telex.tty
        self.config = telex.config
        self.g = self.config["telegram"]

    def ask(self, prompt: str) -> str | None:
        return self.telex.ask(prompt)

    def run(self) -> None:
        tty, g = self.tty, self.g
        actions = {"O": self.who_may_send, "F": lambda: self.toggle("filter"),
                   "H": lambda: self.toggle("hold"), "W": self.words, "A": self.waiting}
        while True:
            number = show_number(normal_number(self.telex.t["number"]) or "")
            waiting = len(self.telex.held.items())
            tty.newline()
            tty.line(f"WEB TELEGRAMS TO {number}")
            from .exchange import telegram_access
            tty.line(f"  O  WHO MAY SEND FROM THE WEB PAGE: {WEB_WORDS[telegram_access(g['web'])]}")
            tty.line(f"  F  WORD FILTER: {'ON' if g['filter'] else 'OFF'}")
            tty.line(f"  W  MORE WORDS FOR THE FILTER: {len(g['filter_words'])}")
            tty.line(f"  H  HOLD THEM UNTIL THE OPERATOR PRINTS THEM: {'ON' if g['hold'] else 'OFF'}")
            tty.line(f"  A  WAITING FOR THE OPERATOR: {waiting}")
            choice = (self.ask("CHOICE, OR CAR RET TO GO BACK: ") or "")[:1]
            if not choice:
                return
            action = actions.get(choice)
            if action is None:
                tty.line("NOT UNDERSTOOD.")
                continue
            action()

    def who_may_send(self) -> None:
        tty = self.tty
        tty.line("  N  NOBODY")
        tty.line("  C  ONLY WITH A CODE: SEND A TELEGRAM PRINTS ONE HERE, GOOD FOR ONE TELEGRAM")
        tty.line("  A  ANYONE WITH THIS STATION'S TELEX NUMBER")
        choice = (self.ask("CHOICE, OR CAR RET TO LEAVE IT: ") or "")[:1]
        access = {"N": "off", "C": "code", "A": "open"}.get(choice)
        if access is None:
            tty.line("NOTHING CHANGED." if not choice else "NOT UNDERSTOOD. NOTHING CHANGED.")
            return
        self.telex.changed({("telegram", "web"): access})
        if access == "open":
            tty.paragraph("ANYONE WITH THIS STATION'S TELEX NUMBER CAN NOW SEND IT A TELEGRAM FROM "
                          "THE WEB PAGE.")

    def toggle(self, key: str) -> None:
        on = not self.g[key]
        self.telex.changed({("telegram", key): on})
        if key == "filter" and not on:
            self.tty.paragraph("THE WORD FILTER IS OFF: WEB TELEGRAMS AND TELEXES PRINT AS THEY "
                               "ARE SENT.")

    def words(self) -> None:
        tty, words = self.tty, list(self.g["filter_words"])
        tty.newline()
        tty.paragraph("MORE WORDS: " + (", ".join(words) if words else "NONE") + ".")
        answer = (self.ask("TYPE WORDS TO ADD, -WORD TO TAKE ONE OFF, OR CAR RET: ") or "").split()
        if not answer:
            return
        for word in answer:
            if word.startswith("-"):
                word = word[1:]
                if word in words:
                    words.remove(word)
            elif word.isalpha() and word not in words and len(words) < 100:
                words.append(word[:20])
        self.telex.changed({("telegram", "filter_words"): words})

    def waiting(self) -> None:
        """Held telegrams: read each, then print it or decline it."""
        tty, held = self.tty, self.telex.held
        while True:
            items = held.items()
            tty.newline()
            if not items:
                tty.line("NO WEB TELEGRAMS ARE WAITING.")
                return
            for n, item in enumerate(items, 1):
                when = stamp(datetime.fromtimestamp(item["sent"])) if item.get("sent") else ""
                tty.line(f"{n:>3}  {when}  TO {item.get('to_name') or 'ANYONE'}"[: tty.width].rstrip())
            answer = (self.ask("NUMBER TO READ, OR CAR RET: ") or "").strip()
            if not answer:
                return
            if not answer.isdigit() or not 1 <= int(answer) <= len(items):
                tty.line("NOT UNDERSTOOD.")
                continue
            item = items[int(answer) - 1]
            tty.newline()
            tty.paragraph(f"TO {item.get('to_name') or 'ANYONE'}: {item['text']} "
                          f"FROM {item.get('sender') or 'NO NAME'}")
            decision = (self.ask("PRINT IT AS A TELEGRAM? YES, NO TO DECLINE IT, "
                                 "OR CAR RET FOR LATER: ") or "").strip()
            if decision.startswith("Y"):
                from .telegrams import print_web_telegram
                try:
                    print_web_telegram(tty, item, self.config)
                except PrintStopped:
                    tty.recover("--- PRINTING STOPPED. IT IS STILL WAITING. ---")
                    continue
                self.settle(item, "printed")
            elif decision.startswith("N"):
                self.settle(item, "declined")
                tty.line("DECLINED.")

    def settle(self, item: dict, state: str) -> None:
        self.telex.held.remove(item["ref"])
        client = self.telex.client
        if client is None:
            return
        try:
            client.telegram_report(item["ref"], state)
        except TelexError as exc:  # the sender's page then goes on saying it is held
            log.warning("telegram %s: could not tell the exchange: %s", item["ref"], exc)
