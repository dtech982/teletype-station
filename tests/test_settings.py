"""SETTINGS at the Teletype: behind the operator code, and saved to config.toml."""

import tempfile
import tomllib
import unittest
from functools import partial
from pathlib import Path

from ttystation.baudot import BaudotCodec
from ttystation.config import load_config
from ttystation.programs import build_menu, load_programs
from ttystation.settings import quiet_hours_text
from ttystation.station import Station
from ttystation.telex import Directory, Mailroom, TelexError, show_number
from ttystation.terminal import Teletype

from .test_core import KeyboardLink
from .test_relay import RelayServer

JOINED = '''[station]
operator_code = "tty1"
[telex]
number = "710 1234"
key = "kkkkkkkkkkkkkkkkkkkkkkkk"
answerback = "1234 WORKSHOP BOS"
'''


class FakeExchange:
    number, answerback = "7101234", "1234 WORKSHOP BOS"

    def __init__(self, fail=False):
        self.profiles = []
        self.fail = fail

    def profile(self, settings):
        if self.fail:
            raise TelexError("the exchange could not be reached")
        self.profiles.append(settings)
        return {"answerback": self.answerback}

    def status(self, numbers):
        return {n: {"answerback": "4271 MUSEUM SEA", "state": "online"} for n in numbers if n == "9104271"}

    def inbox(self, after, absent=False):
        return {"latest": 0, "items": []}

    def whoami(self):
        return {"number": self.number, "answerback": self.answerback, "name": "WORKSHOP", "place": "",
                "listed": True, "accept": "open", "approved": [], "block": []}


class SettingsTests(unittest.TestCase):
    def make(self, typed, text=JOINED, joined=True, fail=False):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = folder / "config.toml"
        self.path.write_text(text)
        self.config, _ = load_config(str(self.path))
        self.config["runtime"] = {"config_path": self.path}
        self.exchange = FakeExchange(fail)
        self.services = {}
        self.mail = None
        if joined:
            self.services["telex"] = self.exchange
            self.services["telex_directory"] = Directory(folder / "dir.json")
            self.mail = Mailroom(self.config, self.exchange, self.services["telex_directory"])
        programs = load_programs(self.config, self.services)
        self.link = KeyboardLink(typed)
        self.tty = Teletype(self.link, partial(BaudotCodec))
        self.station = Station(self.tty, self.config, programs, build_menu(self.config, programs),
                               mail=self.mail, services=self.services)
        return self.station

    def out(self):
        return BaudotCodec().decode(bytes(self.link.sent))

    def saved(self):
        return tomllib.loads(self.path.read_text())

    def keys(self):
        """Every program on the menu, in submenus too (SEND A TELEX is under SEND A MESSAGE)."""
        return [k for e in self.station.entries for k in [e.key, *(p.key for p in getattr(e, "items", []))]]

    def test_locked_without_a_code(self):
        self.make(["X"], text="").operator("SETTINGS")
        self.assertIn("SETTINGS ARE LOCKED UNTIL AN OPERATOR CODE IS SET ON THE", self.out())
        self.assertNotIn("TELEX SETTINGS", self.out())

    def test_code_is_typed_over_a_blot(self):
        self.make(["TTY1", ""]).operator("SETTINGS")
        out = self.out()
        self.assertIn("OPERATOR CODE: MMMMMMMMMMMM\r               WWWWWWWWWWWW\r", out)
        self.assertIn("SETTINGS\r\n  T  TELEX", out)
        self.assertIn("LEFT SETTINGS.", out)

    def test_wrong_codes_lock_it_for_a_while(self):
        station = self.make(["A", "B", "C", "TTY1"])
        for _ in range(3):
            station.operator("SETTINGS")
        station.operator("SETTINGS")  # the right code, but too late
        out = self.out()
        self.assertEqual(out.count("NOT UNDERSTOOD."), 2)
        self.assertEqual(out.count("TOO MANY WRONG CODES"), 2)
        self.assertNotIn("LEFT SETTINGS", out)

    def test_who_may_send_and_quiet_hours(self):
        self.make(["TTY1", "T", "W", "A", "Q", "2200-0700", "", ""]).operator("SETTINGS")
        telex = self.saved()["telex"]
        self.assertEqual((telex["accept"], telex["quiet_hours"]), ("approved", "22:00-07:00"))
        self.assertEqual(self.exchange.profiles[-1]["accept"], "approved")  # told at once
        self.assertEqual(self.mail.quiet, (1320, 420))  # the mailroom took it up
        self.assertIn("WHO MAY SEND: APPROVED LIST ONLY", self.out())

    def test_block_the_last_sender(self):
        station = self.make(["TTY1", "T", "B", "L", "", "", ""])
        self.mail.last_sender = ("3105555", "5555 PEST LON")
        self.config["telex"]["approved"] = ["310 5555"]
        station.operator("SETTINGS")
        self.assertIn("LAST SENDER: 310 5555  5555 PEST LON", self.out())
        telex = self.saved()["telex"]
        self.assertEqual((telex["block"], telex["approved"]), (["310 5555"], []))
        self.assertEqual(self.mail.block, {"3105555"})

    def test_approve_checks_the_number(self):
        self.make(["TTY1", "T", "P", "A", "3100000", "A", "910 4271", "R", "910 4271", "", "", ""]) \
            .operator("SETTINGS")
        out = self.out()
        self.assertIn("NP  NO SUCH NUMBER. NOTHING CHANGED.", out)
        self.assertIn("NUMBER: \r\n4271 MUSEUM SEA\r\nSAVED.", out)  # its answerback, to check
        self.assertEqual(self.saved()["telex"]["approved"], [])  # and removed again

    def test_unreachable_exchange_still_saves(self):
        self.make(["TTY1", "T", "E", "NO", "", ""], fail=True).operator("SETTINGS")
        self.assertFalse(self.saved()["telex"]["listed"])
        self.assertIn("THE EXCHANGE CANNOT BE REACHED NOW", self.out())

    def test_answerback(self):
        self.make(["TTY1", "T", "A", "WHITE HOUSE", "", "", "", ""]).operator("SETTINGS")
        self.assertEqual(self.saved()["telex"]["answerback"], "1234 WHITE HOUSE")
        self.assertEqual(self.tty.answerback, "1234 WHITE HOUSE")  # WRU answers with it

    def test_too_long_is_refused_never_cut(self):
        long_name = "THE GRAND MUSEUM OF TELEGRAPHY AND TELEPRINTERS"  # 47
        self.make(["TTY1", "T", "A", "WHITE HOUSE WEST WING", "WHITE HOUSE",  # 26 with the figures
                   long_name, "TELEPRINTER MUSEUM", "", "", ""]).operator("SETTINGS")
        out = self.out()
        self.assertIn("ANSWERBACK (UP TO 20 WITH THE FIGURES, STARTING 1234):", out)
        self.assertIn("NAME (UP TO 40):", out)
        self.assertIn("THAT IS 26 CHARACTERS WITH THE FIGURES (1234 WHITE HOUSE WEST WING);", out)
        self.assertIn("THAT IS 47 CHARACTERS; THE MOST IS 40.", out)
        telex = self.saved()["telex"]
        self.assertEqual((telex["answerback"], telex["name"]), ("1234 WHITE HOUSE", "TELEPRINTER MUSEUM"))
        self.assertEqual(self.exchange.profiles[-1]["name"], "TELEPRINTER MUSEUM")

    def test_a_new_name_offers_a_new_answerback(self):
        self.make(["TTY1", "T", "A", "", "MUSEUM OF FLIGHT", "", "YES", "", ""]).operator("SETTINGS")
        self.assertIn("ANSWERBACK FROM THE NEW NAME: 1234 MUSEUM SAN?", self.out())
        telex = self.saved()["telex"]
        self.assertEqual((telex["name"], telex["answerback"]), ("MUSEUM OF FLIGHT", "1234 MUSEUM SAN"))
        self.assertEqual(self.tty.answerback, "1234 MUSEUM SAN")

    def test_a_new_name_can_keep_the_answerback(self):
        self.make(["TTY1", "T", "A", "", "MUSEUM OF FLIGHT", "", "NO", "", ""]).operator("SETTINGS")
        telex = self.saved()["telex"]
        self.assertEqual((telex["name"], telex["answerback"]), ("MUSEUM OF FLIGHT", "1234 WORKSHOP BOS"))

    def test_the_computer_refuses_a_name_too_long_before_joining(self):
        import contextlib, io
        from ttystation.__main__ import main
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = folder / "config.toml"
        path.write_text("[telex]\n")
        with contextlib.redirect_stdout(io.StringIO()) as said:
            code = main(["telex", "join", "--area", "910", "--name", "X" * 41, "--config", str(path)])
        self.assertEqual(code, 1)
        self.assertIn("--name is too long: at most 40 characters", said.getvalue())

    def with_copies(self, typed, n=2):
        from datetime import datetime
        from ttystation.telex import Received
        station = self.make(typed)
        received = Received.for_config(self.config)
        for number in range(1, n + 1):
            received.add({"type": "message", "number": number, "from": "9104271", "to": "7101234",
                          "from_answerback": "4271 MUSEUM SEA", "to_answerback": "1234 WORKSHOP BOS",
                          "text": f"TELEX NUMBER {number}", "sent": datetime(2026, 12, 5, 9).timestamp()})
        self.services["telex_received"] = received
        return station, received

    def test_reprint_one_or_all(self):
        station, _ = self.with_copies(["TTY1", "T", "R", "2", "A", "", "", ""])
        station.operator("SETTINGS")
        out = self.out()
        self.assertIn("  R  REPRINT RECEIVED TELEXES (2)", out)
        self.assertIn("RECEIVED TELEXES KEPT HERE: 2 (THE LAST 20, UP TO 30 DAYS)", out)
        self.assertIn("  1  ", out)
        self.assertEqual(out.count("COPY. FIRST PRINTED HERE"), 3)  # one, then both
        first = out.index("TELEX NUMBER 1")  # item 2 is the older one: telex 1
        self.assertLess(out.index("TELEX NUMBER 1", first + 1), out.index("TELEX NUMBER 2"))  # all: oldest first
        self.assertIn("ZCZC 0001", out)
        self.assertIn("NNNN", out)

    def test_clear_and_keep_fewer(self):
        station, received = self.with_copies(["TTY1", "T", "R", "K", "1", "", "C", "YES", "", "", ""], n=3)
        station.operator("SETTINGS")
        out = self.out()
        self.assertEqual(self.saved()["telex"]["keep"], 1)
        self.assertIn("RECEIVED TELEXES KEPT HERE: 1 (THE LAST 1, UP TO 30 DAYS)", out)
        self.assertIn("CLEARED.", out)
        self.assertEqual(received.items(), [])

    def test_break_stops_only_the_reprint(self):
        from ttystation.terminal import PrintStopped
        station, _ = self.with_copies(["TTY1", "T", "R", "1", "", "", ""])
        original = self.tty.paragraph
        calls = []

        def stop_once(*a, **kw):
            if not calls:
                calls.append(1)
                raise PrintStopped("break")
            return original(*a, **kw)
        self.tty.paragraph = stop_once
        station.operator("SETTINGS")
        out = self.out()
        self.assertIn("REPRINT STOPPED", out)
        self.assertIn("LEFT SETTINGS.", out)  # and SETTINGS carried on to the end

    def test_inbox_on_the_computer(self):
        import contextlib, io
        from ttystation.__main__ import main
        self.with_copies([], n=2)
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(main(["telex", "inbox", "--config", str(self.path)]), 0)
        said = said.getvalue()
        self.assertIn("Received telexes kept here: 2", said)
        self.assertLess(said.index("TELEX NUMBER 1"), said.index("TELEX NUMBER 2"))

    def test_directory_notes_are_in_settings(self):
        station = self.make(["TTY1", "T", "D", "N", "910 4271", "AUNT RUTH", "", ""])
        self.services["telex_directory"].met("9104271", "4271 MUSEUM SEA")
        station.operator("SETTINGS")
        self.assertEqual(self.services["telex_directory"].entries["9104271"]["note"], "AUNT RUTH")
        # ...and not in the visitor's TELEX menu.
        link = KeyboardLink(["D", ""])
        telex = next(p for p in station.programs if p.name == "telex")
        telex.run(Teletype(link, partial(BaudotCodec)))
        visitor = BaudotCodec().decode(bytes(link.sent))
        self.assertIn("(AUNT RUTH)", visitor)
        self.assertNotIn("NOTE", visitor)
        self.assertNotIn("REMOVE", visitor)

    def test_telex_off_and_on(self):
        station = self.make(["TTY1", "T", "O", "O", "", ""])
        self.assertIn("X", self.keys())
        station.operator("SETTINGS")
        out = self.out()
        self.assertIn("TELEX IS OFF: IT IS OFF THE MENU", out)
        self.assertIn("TELEX IS ON: IT IS ON THE MENU", out)
        self.assertIn("X", self.keys())
        self.assertTrue(self.saved()["telex"]["enabled"])
        station.mail.stop()

    def test_turning_off_removes_it(self):
        station = self.make(["TTY1", "T", "O", "", ""])
        station.operator("SETTINGS")
        self.assertNotIn("X", self.keys())
        self.assertNotIn("telex", self.services)
        self.assertIsNone(station.mail)
        self.assertFalse(self.saved()["telex"]["enabled"])

    def test_join_from_the_teletype(self):
        with RelayServer() as server:
            text = f'[station]\noperator_code = "tty1"\n[telex]\nurl = "{server.url}"\n'
            station = self.make(["TTY1", "T", "J", "910", "MUSEUM OF FLIGHT", "SEATTLE", "", ""],
                                text=text, joined=False)
            self.assertIn("X", self.keys())                 # on the menu, explaining telex
            self.assertNotIn("telex", self.services)
            station.operator("SETTINGS")
            telex = self.saved()["telex"]
            self.assertRegex(telex["number"], r"^910 \d{4}$")
            self.assertTrue(telex["answerback"].endswith(" MUSEUM SEA"))
            self.assertGreaterEqual(len(telex["key"]), 20)
            self.assertIn("X", self.keys())
            self.assertIn(f"THIS STATION IS NOW TELEX {telex['number']}", self.out())
            station.mail.stop()

    def test_leaving_the_network_at_the_teletype(self):
        from ttystation.telex import TelexClient
        from .test_relay import TOKEN
        with RelayServer() as server:
            me = TelexClient(server.url)
            record = me.join("910", {"name": "DESKTOP"})
            # A relay token gives no power over other stations: X is only "leave".
            text = (f'[station]\noperator_code = "tty1"\n[relay]\ntoken = "{TOKEN}"\n'
                    f'[telex]\nurl = "{server.url}"\nnumber = "{record["number"]}"\n'
                    f'key = "{me.key}"\nanswerback = "{record["answerback"]}"\n')
            self.make(["TTY1", "T", "X", "910 9999", "", ""], text=text, joined=False).operator("SETTINGS")
            self.assertIn("X  LEAVE THE TELEX NETWORK", self.out())
            self.assertNotIn("REMOVE A STATION", self.out())
            self.assertIn("NOT THE SAME NUMBER. NOTHING CHANGED.", self.out())
            self.assertEqual(me.whoami()["number"], record["number"])  # still on

            station = self.make(["TTY1", "T", "X", record["number"], "", ""], text=text, joined=False)
            station.operator("SETTINGS")
            out = self.out()
            self.assertIn("RETIRED: NO STATION CAN HAVE IT AGAIN", out)
            self.assertIn("HAS LEFT THE NETWORK", out)
            self.assertIn("THIS STATION IS OFF THE TELEX NETWORK", out)
            self.assertIn("TELEX SETTINGS  NOT ON THE NETWORK", out)  # and J offers a new number
            telex = self.saved()["telex"]
            self.assertEqual((telex["number"], telex["key"], telex["answerback"]), ("", "", ""))
            self.assertIn("X", self.keys())                 # still on the menu, now explaining
            self.assertNotIn("telex", self.services)
            self.assertIsNone(station.mail)
            with self.assertRaises(TelexError):
                me.whoami()

    def test_leave_and_join_again_on_the_computer(self):
        import contextlib, io
        from unittest import mock
        from ttystation.__main__ import main
        from ttystation.telex import TelexClient
        from .test_relay import OWNER, TOKEN
        with RelayServer() as server:
            folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
            path = folder / "config.toml"
            me, other = TelexClient(server.url), TelexClient(server.url)
            record = me.join("910", {"name": "DESKTOP"})
            other.join("710", {"name": "SOMEONE ELSE"})
            path.write_text(f'[relay]\ntoken = "{TOKEN}"\n[telex]\nurl = "{server.url}"\n'
                            f'number = "{record["number"]}"\nkey = "{me.key}"\n')
            run = lambda *a: main(["telex", *a, "--config", str(path)])
            with contextlib.redirect_stdout(io.StringIO()) as said:
                self.assertEqual(run("join", "--area", "910"), 1)  # still on the network
                # The relay token removes no one; the owner's own token does.
                with mock.patch("getpass.getpass", return_value=TOKEN):
                    self.assertEqual(run("remove", other.number), 1)
                self.assertEqual(other.whoami()["number"], other.number)
                with mock.patch("getpass.getpass", return_value=OWNER):
                    self.assertEqual(run("remove", other.number), 0)
                with mock.patch("builtins.input", return_value=show_number(record["number"])):
                    self.assertEqual(run("leave"), 0)
                self.assertEqual(tomllib.loads(path.read_text())["telex"]["number"], "")
                path.write_text(path.read_text().replace('number = ""',
                                                         f'number = "{record["number"]}"', 1)
                                .replace('key = ""', f'key = "{me.key}"', 1))  # an old copy
                self.assertEqual(run("join", "--area", "910"), 0)
            said = said.getvalue()
            self.assertIn("was removed from the telex network", said)
            self.assertIn("has left the network", said)
            self.assertIn("is no longer on the exchange", said)
            with self.assertRaises(TelexError):
                other.whoami()
            fresh = tomllib.loads(path.read_text())["telex"]
            self.assertNotEqual(fresh["number"].replace(" ", ""), record["number"])

    def test_update_and_longphoto_inside_settings(self):
        station = self.make(["TTY1", "C", ""])
        calls = []
        station.doctor = lambda: calls.append("doctor")
        station.operator("SETTINGS")
        self.assertEqual(calls, ["doctor"])

    def test_quiet_hours_text(self):
        self.assertEqual(quiet_hours_text("22:00-07:00"), "22:00-07:00")
        self.assertEqual(quiet_hours_text("22-7"), "22:00-07:00")
        self.assertEqual(quiet_hours_text("NONE"), "")
        self.assertIsNone(quiet_hours_text("25-7"))
        self.assertIsNone(quiet_hours_text("LATE"))


if __name__ == "__main__":
    unittest.main()


def screen(raw: str) -> list[str]:
    """What a terminal shows for raw output: CR goes back to the line's start."""
    lines, line, col = [], [], 0
    for ch in raw:
        if ch == "\r":
            col = 0
        elif ch == "\n":
            lines.append("".join(line).rstrip())
            line, col = [], 0
        elif ch != "\a":
            line[col:col + 1] = [ch] if col < len(line) else [" "] * (col - len(line)) + [ch]
            col += 1
    return lines + ["".join(line).rstrip()]


class SimulatorBlotTests(unittest.TestCase):
    def make(self, typed, secret):
        import io
        from ttystation.terminal import ConsoleLink
        self.stream = io.StringIO()
        self.plain, self.hidden = list(typed), list(secret)
        def typed_line(lines):  # the terminal moves to a new line when RETURN is pressed
            self.stream.write("\n")
            return lines.pop(0)
        link = ConsoleLink(partial(BaudotCodec), speed=0, stream=self.stream,
                           input_fn=lambda: typed_line(self.plain),
                           secret_fn=lambda: typed_line(self.hidden))
        return Teletype(link, partial(BaudotCodec)), link

    def test_the_patch_shows_as_a_black_bar_and_the_code_is_hidden(self):
        tty, link = self.make([], ["TTY1"])
        self.assertEqual(tty.read_secret("OPERATOR CODE: ", timeout=5), "TTY1")
        tty.line("SETTINGS")
        shown = screen(self.stream.getvalue())
        self.assertEqual(shown[0], "OPERATOR CODE: " + "█" * 12)
        self.assertEqual(shown[1], "SETTINGS")  # a fresh line after RETURN, not more overstrike
        self.assertNotIn("TTY1", self.stream.getvalue())
        self.assertFalse(link.hide_input)

    def test_ordinary_questions_are_not_hidden(self):
        tty, _ = self.make(["X"], [])
        self.assertEqual(tty.read_line("SELECTION: ", timeout=5), "X")

    def test_paper_rules(self):
        tty, _ = self.make([], [])
        tty.write("AB C\r   D")
        self.assertEqual(screen(self.stream.getvalue()), ["AB █"])  # spaces keep the ink
