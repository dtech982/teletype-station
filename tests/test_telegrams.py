"""Telegrams from the web page, the word filter, and holding them for the operator."""

import contextlib
import copy
import io
import tempfile
import unittest
from datetime import datetime
from functools import partial
from pathlib import Path

from ttystation.baudot import BaudotCodec
from ttystation.config import DEFAULTS, load_config
from ttystation.exchange import TELEGRAM_FROM, Exchange
from ttystation.jobs import JobError
from ttystation.programs import build_menu, load_programs
from ttystation.ratelimit import MemoryStore
from ttystation.station import Station
from ttystation.telegrams import Held
from ttystation.telex import Directory, Mailroom
from ttystation.terminal import Teletype
from ttystation.wordfilter import WordFilter

from .test_core import FakeLink, KeyboardLink

KEY_A, KEY_B = "a" * 24, "b" * 24


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


class WordFilterTests(unittest.TestCase):
    def test_disguised_words_are_caught(self):
        f = WordFilter()
        for text in ("FUCK", "f u c k", "F.U.C.K", "F-U-C-K-I-N-G", "fuuuuck", "phuck", "sh1t",
                     "5h!t", "a55", "@ss", "B1TCH", "WHAT THE SHITTY DAY", "Motherf*cker"):
            self.assertIsNotNone(f.check(text), text)

    def test_innocent_words_are_not(self):
        f = WordFilter()
        for text in ("CLASS ASSIST SCUNTHORPE SHIITAKE", "PISSARRO DICKENS COCKPIT", "RETARDANT",
                     "MEET AT 4 PM IN 1964", "GR8 FUN", "GLASS BASS SUSSEX ASSASSIN", "U S A",
                     "A S A P", "HELL AND DAMN"):
            self.assertIsNone(f.check(text), text)

    def test_a_station_adds_its_own_words(self):
        f = WordFilter(["darn"])
        self.assertEqual(f.check("D4RN IT"), "DARN")
        self.assertEqual(f.check("DARNS"), "DARNS")
        self.assertIsNone(WordFilter().check("DARN"))


class ExchangeTelegramTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.ex = Exchange(MemoryStore(self.clock), self.clock)
        self.a = self.ex.handle({"action": "join", "area": "910", "key": KEY_A, "name": "MUSEUM",
                                 "place": "SAN JOSE, CALIF.", "telegrams": True}, {}, "1.1.1.1", None)
        self.b = self.ex.handle({"action": "join", "area": "710", "key": KEY_B, "name": "WORKSHOP"},
                                {}, "1.1.1.1", None)

    def web(self, action, ip="2.2.2.2", **data):
        return self.ex.handle({"action": action, **data}, {}, ip, None)

    def station(self, who, key, **data):
        return self.ex.handle(data, {"x-telex-number": who["number"], "authorization": f"Bearer {key}"},
                              "1.1.1.1", None)

    def send(self, text="Happy birthday. See you Saturday.", ip="2.2.2.2", **more):
        return self.web("telegram", ip, number=self.a["number"], to="Margaret", text=text,
                        sender="Dima", **more)

    def test_only_stations_that_take_telegrams_are_found(self):
        found = self.web("telegram_station", number=self.a["number"])
        self.assertEqual((found["name"], found["place"]), ("MUSEUM", "SAN JOSE, CALIF."))
        for number in (self.b["number"], "5109999"):  # not taking them, or no such station
            with self.assertRaises(JobError) as caught:
                self.web("telegram_station", number=number)
            self.assertEqual(caught.exception.status, 404)

    def test_preview_is_the_typed_blank(self):
        shown = self.web("telegram_preview", number=self.a["number"], to="Margaret",
                         text="Happy birthday.", sender="Dima")
        text = "\n".join(shown["lines"])
        self.assertIn("T E L E G R A M", text)
        self.assertIn("SAN JOSE, CALIF.", text)
        self.assertIn("CK 4 PD WEB", text)
        self.assertIn("MARGARET\nHAPPY BIRTHDAY STOP DIMA", text)
        self.assertEqual((shown["words"], shown["problem"]), (4, None))
        rude = self.web("telegram_preview", number=self.a["number"], to="", text="what the sh1t", sender="")
        self.assertIn("reword", rude["problem"])

    def test_send_print_and_receipt(self):
        sent = self.send()
        ref = sent["ref"]
        status = self.web("telegram_status", ref=ref)
        self.assertEqual(status["state"], "waiting")
        self.assertIn("HAPPY BIRTHDAY STOP SEE YOU SATURDAY STOP DIMA", "\n".join(status["lines"]))
        self.assertIn("PD WEB", "\n".join(status["lines"]))
        item = self.station(self.a, KEY_A, action="inbox", after=0)["items"][0]
        self.assertEqual((item["type"], item["ref"], item["to_name"], item["sender"]),
                         ("telegram", ref, "MARGARET", "DIMA"))
        self.station(self.a, KEY_A, action="delivered", number=item["number"], receipt=False,
                     state="printed")
        status = self.web("telegram_status", ref=f"{ref[:4]}-{ref[4:].lower()}")
        self.assertEqual((status["state"], status["name"]), ("printed", "MUSEUM"))
        self.assertEqual(self.station(self.a, KEY_A, action="inbox", after=0)["items"], [])

    def test_held_then_printed_later(self):
        ref = self.send()["ref"]
        self.station(self.a, KEY_A, action="delivered", number=1, receipt=False, state="held")
        self.assertEqual(self.web("telegram_status", ref=ref)["state"], "held")
        with self.assertRaises(JobError):  # another station cannot speak for it
            self.station(self.b, KEY_B, action="telegram_report", ref=ref, state="printed")
        self.station(self.a, KEY_A, action="telegram_report", ref=ref, state="declined")
        self.assertEqual(self.web("telegram_status", ref=ref)["state"], "declined")

    def test_refused_words_and_length(self):
        for text in ("You are an @ss.", " ".join(["WORD"] * 51), ""):
            with self.assertRaises(JobError) as caught:
                self.send(text=text)
            self.assertEqual(caught.exception.status, 400)
        self.station(self.a, KEY_A, action="profile", filter=False)
        self.assertIn("ref", self.send(text="You are an @ss."))  # this station chose no filter

    def test_station_words_are_filtered_too(self):
        self.station(self.a, KEY_A, action="profile", filter_words=["darn", "it's ok"])
        with self.assertRaises(JobError):
            self.send(text="D4RN")

    def test_limits(self):
        for _ in range(TELEGRAM_FROM[0]):
            self.send()
        with self.assertRaises(JobError) as caught:
            self.send()
        self.assertEqual(caught.exception.status, 429)
        self.assertIn("ref", self.send(ip="3.3.3.3"))  # another address still can

    def test_code_only(self):
        self.station(self.a, KEY_A, action="profile", telegrams="code")
        self.assertEqual(self.web("telegram_station", number=self.a["number"])["access"], "code")
        self.assertIn("lines", self.web("telegram_preview", number=self.a["number"], text="HI"))
        with self.assertRaises(JobError) as caught:
            self.send()                       # no code
        self.assertEqual(caught.exception.status, 403)
        code = self.station(self.a, KEY_A, action="telegram_code")["code"]
        self.assertRegex(code, r"^[A-Z0-9]{4}$")
        self.assertIn("ref", self.send(code=f" {code[:2]}-{code[2:].lower()}"))
        with self.assertRaises(JobError):     # one telegram a code
            self.send(code=code)

    def test_codes_cannot_be_guessed(self):
        self.station(self.a, KEY_A, action="profile", telegrams="code")
        for _ in range(10):
            with self.assertRaises(JobError) as caught:
                self.send(code="ZZZZ", ip="4.4.4.4")
            self.assertEqual(caught.exception.status, 403)
        code = self.station(self.a, KEY_A, action="telegram_code")["code"]
        with self.assertRaises(JobError) as caught:  # even the right one, from that address
            self.send(code=code, ip="4.4.4.4")
        self.assertEqual(caught.exception.status, 429)

    def test_no_codes_when_off(self):
        with self.assertRaises(JobError) as caught:
            self.station(self.b, KEY_B, action="telegram_code")
        self.assertEqual(caught.exception.status, 403)

    def test_old_true_means_open(self):
        self.station(self.b, KEY_B, action="profile", telegrams=True)
        self.assertEqual(self.web("telegram_station", number=self.b["number"])["access"], "open")

    def test_unknown_receipt(self):
        with self.assertRaises(JobError) as caught:
            self.web("telegram_status", ref="ZZZZZZZZ")
        self.assertEqual(caught.exception.status, 404)


class FakeClient:
    number, answerback = "9101234", "1234 MUSEUM SJ"

    def __init__(self, items=()):
        self.items = list(items)
        self.confirmed, self.reports, self.profiles = [], [], []

    def profile(self, settings):
        self.profiles.append(settings)
        return {"answerback": self.answerback}

    def inbox(self, after, absent=False):
        items = [i for i in self.items if i["number"] > after]
        return {"latest": max([i["number"] for i in self.items], default=0), "items": items}

    def delivered(self, number, receipt=True, state=None):
        self.confirmed.append((number, receipt, state))

    def telegram_report(self, ref, state):
        self.reports.append((ref, state))

    def telegram_code(self):
        if getattr(self, "fail", None):
            raise self.fail
        return {"code": "K7HX", "minutes": 30}

    def share(self, lines, telegram):
        if getattr(self, "fail", None):
            raise self.fail
        self.shared = (lines, telegram)
        return {"code": "K7Q4MX2P", "days": 30}


def telegram(number, text="HAPPY BIRTHDAY. SEE YOU SATURDAY.", ref="K7Q4MX2P"):
    return {"type": "telegram", "number": number, "to": "9101234", "ref": ref, "to_name": "MARGARET",
            "text": text, "sender": "DIMA", "sent": datetime(2026, 12, 6, 12, 5).timestamp()}


def telex(number, text="COME TO THE SHOW."):
    return {"type": "message", "number": number, "from": "7104271", "from_answerback": "4271 SHOP",
            "to": "9101234", "text": text, "sent": datetime(2026, 12, 6, 9, 0).timestamp()}


class MailroomTelegramTests(unittest.TestCase):
    def make(self, items, **telegram_settings):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = copy.deepcopy(DEFAULTS)
        self.config["station"].update(cache_dir=str(self.folder), name="TELETYPE STATION")
        self.config["telex"].update(enabled=True, number="9101234")
        self.config["telegram"].update({"web": True, **telegram_settings})
        self.client = FakeClient(items)
        self.held = Held(self.folder / "held.json")
        self.link = FakeLink()
        self.tty = Teletype(self.link, partial(BaudotCodec))
        mail = Mailroom(self.config, self.client, Directory(self.folder / "dir.json"), held=self.held)
        mail.fetch()
        mail.run(self.tty, 0)
        return mail

    def out(self):
        return BaudotCodec().decode(bytes(self.link.sent)).replace("\r", "")

    def test_a_reply_says_what_it_answers(self):
        self.make([{**telegram(1), "reply_to": "TS004"}])
        self.assertIn("CK 8 PD WEB REPLY TO TS004", self.out())

    def test_prints_on_the_blank(self):
        self.make([telegram(1)])
        out = self.out()
        self.assertIn("T E L E G R A M", out)
        self.assertIn("TS001 CK 8 PD WEB", out)
        self.assertIn("1205P", out)
        self.assertIn("MARGARET\nHAPPY BIRTHDAY STOP SEE YOU SATURDAY STOP DIMA", out)
        self.assertEqual(self.client.confirmed, [(1, False, "printed")])
        self.assertTrue(self.client.profiles[0]["telegrams"])  # the exchange is told it takes them

    def test_not_taken_when_switched_off(self):
        self.make([telegram(1)], web=False)
        self.assertNotIn("TELEGRAM", self.out())
        self.assertEqual(self.client.confirmed, [(1, False, "declined")])

    def test_filter_declines(self):
        self.make([telegram(1, text="SH1T HAPPENS")])
        self.assertEqual(self.out(), "")
        self.assertEqual(self.client.confirmed, [(1, False, "declined")])

    def test_hold_waits_for_the_operator(self):
        self.make([telegram(1)], hold=True)
        self.assertIn("FOR THE OPERATOR: A TELEGRAM FROM THE WEB IS WAITING", self.out())
        self.assertNotIn("T E L E G R A M", self.out())
        self.assertEqual(self.client.confirmed, [(1, False, "held")])
        held = self.held.items()
        self.assertEqual([h["ref"] for h in held], ["K7Q4MX2P"])
        self.assertEqual((self.folder / "held.json").stat().st_mode & 0o777, 0o600)

    def test_filter_stops_a_telex_too(self):
        self.make([telex(1, "YOU ARE AN A55"), telex(2)])
        out = self.out()
        self.assertIn("A TELEX FROM 710 4271 WAS NOT PRINTED. THE WORD FILTER STOPPED IT.",
                      out.replace("\n", " "))
        self.assertIn("COME TO THE SHOW.", out)
        self.assertNotIn("A55", out)
        self.assertEqual(self.client.confirmed, [(1, False, None), (2, True, None)])

    def test_filter_off(self):
        self.make([telex(1, "YOU ARE AN A55")], filter=False)
        self.assertIn("YOU ARE AN A55", self.out())


class OperatorTests(unittest.TestCase):
    TEXT = '''[station]
operator_code = "tty1"
name = "TELETYPE STATION"
[telex]
number = "910 1234"
key = "kkkkkkkkkkkkkkkkkkkkkkkk"
answerback = "1234 MUSEUM SJ"
[telegram]
web = true
hold = true
'''

    def make(self, typed):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = folder / "config.toml"
        from .test_relay import dead_url
        self.path.write_text(self.TEXT.replace("[telex]", f'[telex]\nurl = "{dead_url()}"'))
        self.config, _ = load_config(str(self.path))
        self.config["runtime"] = {"config_path": self.path}
        self.client = FakeClient()
        self.held = Held.for_config(self.config)
        self.held.add(telegram(1))
        self.held.add(telegram(2, text="SECOND ONE.", ref="AAAABBBB"))
        services = {"telex": self.client, "telegrams_held": self.held,
                    "telex_directory": Directory(folder / "dir.json")}
        mail = Mailroom(self.config, self.client, services["telex_directory"], held=self.held)
        programs = load_programs(self.config, services)
        self.link = KeyboardLink(typed)
        self.tty = Teletype(self.link, partial(BaudotCodec))
        return Station(self.tty, self.config, programs, build_menu(self.config, programs),
                       mail=mail, services=services)

    def out(self):
        return BaudotCodec().decode(bytes(self.link.sent)).replace("\r", "")

    def test_print_one_decline_another(self):
        station = self.make(["TTY1", "T", "G", "A", "1", "YES", "1", "NO", "", "", "", ""])
        station.operator("SETTINGS")
        out = self.out()
        self.assertIn("  G  WEB TELEGRAMS: FROM ANYONE, 2 WAITING", out)
        self.assertIn("  A  WAITING FOR THE OPERATOR: 2", out)
        self.assertIn("TO MARGARET: HAPPY BIRTHDAY. SEE YOU SATURDAY. FROM DIMA", out)
        self.assertIn("T E L E G R A M", out)
        self.assertIn("DECLINED.", out)
        self.assertEqual(self.client.reports, [("K7Q4MX2P", "printed"), ("AAAABBBB", "declined")])
        self.assertEqual(self.held.items(), [])

    def test_switches_and_words(self):
        station = self.make(["TTY1", "T", "G", "O", "C", "F", "W", "DARN HECK", "", "", "", ""])
        station.operator("SETTINGS")
        import tomllib
        saved = tomllib.loads(self.path.read_text())["telegram"]
        self.assertEqual((saved["web"], saved["filter"], saved["filter_words"]),
                         ("code", False, ["DARN", "HECK"]))
        self.assertEqual(self.client.profiles[-1]["telegrams"], "code")
        self.assertEqual(self.client.profiles[-1]["filter_words"], ["DARN", "HECK"])
        self.assertIn("THE WORD FILTER IS OFF", self.out())

    def test_held_and_decline_on_the_computer(self):
        from ttystation.__main__ import main
        self.make([])
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(main(["telex", "held", "--config", str(self.path)]), 0)
        self.assertIn("Web telegrams waiting for the operator: 2", said.getvalue())
        self.assertIn("TO MARGARET: HAPPY BIRTHDAY. SEE YOU SATURDAY. FROM DIMA", said.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as said:  # the exchange cannot be reached
            self.assertEqual(main(["telex", "decline", "2", "--config", str(self.path)]), 0)
        self.assertIn("Declined", said.getvalue())
        self.assertEqual([h["ref"] for h in self.held.items()], ["K7Q4MX2P"])


class ProgramTests(unittest.TestCase):
    """SEND A TELEGRAM says how to send one from a phone, and prints a code."""

    def run_program(self, typed, web, client=True, fail=None):
        from ttystation.programs.telegram import TelegramProgram
        folder = self.enterContext(tempfile.TemporaryDirectory())
        config = copy.deepcopy(DEFAULTS)
        config["station"].update(cache_dir=folder, name="TELETYPE STATION")
        config["telex"].update(enabled=True, number="9103561", key="k" * 24)
        config["relay"]["url"] = "https://teletype-station.vercel.app"
        config["telegram"]["web"] = web
        services = {}
        if client:
            services["telex"] = FakeClient()
            services["telex"].fail = fail
        link = KeyboardLink(typed)
        tty = Teletype(link, partial(BaudotCodec))
        TelegramProgram({**config["telegram"], "idle_timeout": 5}, config, services).run(tty)
        return BaudotCodec().decode(bytes(link.sent)).replace("\r", "").replace("\n", " ")

    def test_open(self):
        out = self.run_program(["MOM", "HOME SOON.", "ADA"], "open")
        self.assertIn("FROM A PHONE OR COMPUTER: GO TO TELETYPE-STATION.VERCEL.APP/TELEGRAM AND "
                      "SEND IT TO TELEX NUMBER 910 3561.", out)
        self.assertIn("TAKES TELEGRAMS FROM ANYONE ON THE INTERNET", out)
        self.assertNotIn("C FOR A CODE", out)
        self.assertIn("HOME SOON STOP ADA", out)

    def test_code(self):
        out = self.run_program(["C"], "code")
        self.assertIn("ONLY WITH A CODE PRINTED HERE", out)
        self.assertIn("CODE  K 7 H X", out)
        self.assertIn("ENTER TELEX NUMBER 910 3561 AND THIS CODE", out)
        self.assertIn("GOOD FOR ONE TELEGRAM, FOR 30 MINUTES", out)
        self.assertNotIn("TO:", out)

    def test_code_mode_can_still_type_here(self):
        out = self.run_program(["", "MOM", "HOME SOON.", "ADA"], "code")
        self.assertIn("C FOR A CODE", out)
        self.assertIn("HOME SOON STOP ADA", out)

    def test_no_code_without_the_exchange(self):
        from ttystation.telex import TelexError
        out = self.run_program(["C", "MOM", "HOME SOON.", "ADA"], "code", fail=TelexError("down"))
        self.assertIn("CANNOT BE REACHED NOW. PLEASE WRITE YOUR TELEGRAM HERE INSTEAD", out)
        self.assertIn("HOME SOON STOP ADA", out)

    def test_off_or_not_on_the_network(self):
        for web, client in (("off", True), ("open", False)):
            out = self.run_program(["MOM", "HOME SOON.", "ADA", "NO"], web, client)
            self.assertNotIn("FROM A PHONE", out)
            self.assertIn("HOME SOON STOP ADA", out)


class SheetTests(unittest.TestCase):
    """Tear lines around a telegram, the size of a real one."""

    def lines(self, message, **settings):
        from ttystation.programs.telegram import TelegramProgram
        config = copy.deepcopy(DEFAULTS)
        config["station"]["cache_dir"] = self.enterContext(tempfile.TemporaryDirectory())
        config["telegram"].update(max_words=0, **settings)
        link = KeyboardLink(["MOM", message, "ADA"])
        TelegramProgram(config["telegram"], config, {}).run(Teletype(link, partial(BaudotCodec)))
        return BaudotCodec().decode(bytes(link.sent)).replace("\r", "").split("\n")

    def tears(self, lines):
        return [i for i, line in enumerate(lines) if "TEAR HERE" in line]

    def test_half_sheet(self):
        lines = self.lines("HOME SOON.")
        top, bottom = self.tears(lines)
        self.assertEqual(bottom - top, 33)
        self.assertEqual(len(lines) - bottom - 1, 7)  # 6 to clear the tear bar, then the line ends
        self.assertLessEqual(max(len(line) for line in lines), 72)

    def test_longer_takes_a_full_sheet(self):
        # (a typed line holds only so much, so a shorter sheet stands in for a long message)
        top, bottom = self.tears(self.lines("HOME SOON.", sheet_lines=30))
        self.assertEqual(bottom - top, 30)
        top, bottom = self.tears(self.lines("HOME SOON.", sheet_lines=44))
        self.assertEqual(bottom - top, 22)

    def test_full_or_none(self):
        top, bottom = self.tears(self.lines("HOME SOON.", sheet="full"))
        self.assertEqual(bottom - top, 66)
        self.assertEqual(self.tears(self.lines("HOME SOON.", sheet="off")), [])

    def test_sizes(self):
        from ttystation.telegram_form import sheet_size, tear_line
        self.assertEqual([sheet_size(n, "auto", 66) for n in (10, 32, 33, 65, 66)], [33, 33, 66, 66, 99])
        self.assertEqual(sheet_size(10, "off", 66), 0)
        for width in (20, 40, 72, 100):
            self.assertLessEqual(len(tear_line(width)), width)


class MainMenuWordTests(unittest.TestCase):
    """MENU at any question goes straight back to the main menu."""

    def station(self, typed):
        config = copy.deepcopy(DEFAULTS)
        config["station"]["operator_code"] = "TTY1"
        config["station"]["cache_dir"] = self.enterContext(tempfile.TemporaryDirectory())
        programs = load_programs(config, {})
        self.link = KeyboardLink(typed)
        tty = Teletype(self.link, partial(BaudotCodec))
        tty.menu_word = True  # as Station.run sets it
        return Station(tty, config, programs, build_menu(config, programs))

    def out(self):
        return BaudotCodec().decode(bytes(self.link.sent)).replace("\r", "")

    def test_from_deep_in_settings(self):
        station = self.station(["TTY1", "S", "MENU"])
        self.assertTrue(station.operator("SETTINGS"))
        out = self.out()
        self.assertIn("TYPE MENU AT ANY QUESTION TO LEAVE SETTINGS", out)
        self.assertIn("ALL SETTINGS. SECTIONS:", out)
        self.assertTrue(out.rstrip().endswith("LEFT SETTINGS."))

    def test_from_a_program(self):
        station = self.station(["MOM", "MENU"])
        telegram = next(p for p in station.programs if p.name == "telegram")
        station.run_program(telegram)
        self.assertIn("MESSAGE: ", self.out())
        self.assertNotIn("FROM:", self.out())
        self.assertNotIn("FAULT", self.out())

    def test_from_a_submenu(self):
        from ttystation.programs import Category
        station = self.station(["MENU"])
        games = next(e for e in station.entries if isinstance(e, Category) and e.key == "G")
        station.submenu(games)  # returns, for the main menu
        self.assertIn("SELECTION: ", self.out())

    def test_only_at_the_station(self):
        link = KeyboardLink(["MENU"])
        tty = Teletype(link, partial(BaudotCodec))  # menu_word off: an answer like any other
        self.assertEqual(tty.read_line("?"), "MENU")


class ShareTests(unittest.TestCase):
    """A telegram typed at a station, shared: read with a delivery code, answered once."""

    def setUp(self):
        self.clock = Clock()
        self.ex = Exchange(MemoryStore(self.clock), self.clock)
        self.a = self.ex.handle({"action": "join", "area": "910", "key": KEY_A, "name": "MUSEUM",
                                 "place": "SAN JOSE, CALIF.", "telegrams": "code"}, {}, "1.1.1.1", None)

    def share(self, text="HOME SOON STOP", lines=("TS001 CK 4 PD MUSEUM", "MOM", "HOME SOON STOP ADA")):
        return self.ex.handle({"action": "telegram_share", "lines": list(lines), "to": "MOM",
                               "text": text, "sender": "ADA", "number": "TS001"},
                              {"x-telex-number": self.a["number"], "authorization": f"Bearer {KEY_A}"},
                              "1.1.1.1", None)

    def web(self, action, ip="2.2.2.2", **data):
        return self.ex.handle({"action": action, **data}, {}, ip, None)

    def test_shared_then_read_by_code(self):
        code = self.share()["code"]
        self.assertEqual(len(code), 8)
        shown = self.web("shared", code=f"{code[:4]}-{code[4:].lower()}")
        self.assertEqual(shown["lines"], ["TS001 CK 4 PD MUSEUM", "MOM", "HOME SOON STOP ADA"])
        self.assertEqual((shown["name"], shown["telegram"]), ("MUSEUM", "TS001"))
        self.assertTrue(shown["can_reply"])
        with self.assertRaises(JobError) as caught:
            self.web("shared", code="ZZZZZZZZ")
        self.assertEqual(caught.exception.status, 404)

    def test_lines_are_cleaned_and_filtered(self):
        code = self.share(lines=["  BOX : \x07 ok", "x" * 300])["code"]
        lines = self.web("shared", code=code)["lines"]
        self.assertEqual(lines[0], "  BOX :  OK")
        self.assertEqual(len(lines[1]), 132)
        with self.assertRaises(JobError):
            self.share(text="WHAT THE SH1T")
        with self.assertRaises(JobError):  # stations only
            self.web("telegram_share", lines=["HI"])

    def test_one_reply_prints_at_the_station(self):
        code = self.share()["code"]
        sent = self.web("reply", code=code, to="ADA", text="Welcome home.", sender="Mom")
        self.assertEqual(sent["name"], "MUSEUM")
        status = self.web("telegram_status", ref=sent["ref"])  # the receipt shows the reply
        self.assertEqual(status["reply_to"], "TS001")
        self.assertIn("PD WEB REPLY TO TS001", "\n".join(status["lines"]))
        self.assertIn("WELCOME HOME STOP MOM", "\n".join(status["lines"]))
        inbox = self.ex.handle({"action": "inbox", "after": 0},
                               {"x-telex-number": self.a["number"], "authorization": f"Bearer {KEY_A}"},
                               "1.1.1.1", None)
        item = inbox["items"][-1]
        self.assertEqual((item["type"], item["reply_to"], item["text"]),
                         ("telegram", "TS001", "WELCOME HOME."))
        shown = self.web("shared", code=code)
        self.assertTrue(shown["replied"])
        self.assertFalse(shown["can_reply"])
        with self.assertRaises(JobError) as caught:
            self.web("reply", code=code, to="ADA", text="Again.", sender="Mom")
        self.assertEqual(caught.exception.status, 409)

    def test_a_rude_reply_does_not_use_up_the_reply(self):
        code = self.share()["code"]
        with self.assertRaises(JobError) as caught:
            self.web("reply", code=code, to="ADA", text="sh1t", sender="Mom")
        self.assertEqual(caught.exception.status, 400)
        self.web("reply", code=code, to="ADA", text="Welcome home.", sender="Mom")

    def test_no_reply_when_the_station_takes_no_telegrams(self):
        code = self.share()["code"]
        self.ex.handle({"action": "profile", "telegrams": "off"},
                       {"x-telex-number": self.a["number"], "authorization": f"Bearer {KEY_A}"},
                       "1.1.1.1", None)
        self.assertFalse(self.web("shared", code=code)["can_reply"])
        with self.assertRaises(JobError) as caught:
            self.web("reply", code=code, to="ADA", text="Hi.", sender="Mom")
        self.assertEqual(caught.exception.status, 403)

    def test_codes_expire(self):
        code = self.share()["code"]
        self.clock.now += 31 * 86400
        with self.assertRaises(JobError):
            self.web("shared", code=code)

    def test_guessing_codes_is_limited(self):
        for _ in range(30):
            with self.assertRaises(JobError):
                self.web("shared", code="ZZZZZZZZ")
        code = self.share()["code"]
        with self.assertRaises(JobError) as caught:
            self.web("shared", code=code)
        self.assertEqual(caught.exception.status, 429)


class ShareProgramTests(unittest.TestCase):
    """SEND A TELEGRAM offers to share it, and types the delivery slip under it."""

    run_program = ProgramTests.run_program

    def test_shared_with_a_slip(self):
        out = self.run_program(["MOM", "HOME SOON.", "ADA", "YES"], "off")
        self.assertIn("SHARE IT ONLINE TOO", out)
        self.assertIn("GO TO TELETYPE-STATION.VERCEL.APP/T", out)
        self.assertIn("DELIVERY CODE  K7Q4-MX2P", out)
        self.assertLess(out.index("DELIVERY CODE"), out.rindex("TEAR HERE"))

    def test_not_shared(self):
        out = self.run_program(["MOM", "HOME SOON.", "ADA", "NO"], "off")
        self.assertNotIn("DELIVERY CODE", out)
        self.assertIn("HOME SOON STOP ADA", out)

    def test_filtered_or_unreachable_still_prints(self):
        from ttystation.telex import TelexError
        out = self.run_program(["MOM", "SH1T HAPPENS.", "ADA", "YES"], "off")
        self.assertIn("NOT SHARED ONLINE", out)
        self.assertNotIn("DELIVERY CODE", out)
        out = self.run_program(["MOM", "HOME SOON.", "ADA", "YES"], "off", fail=TelexError("down"))
        self.assertIn("PRINTS HERE ONLY", out)
        self.assertIn("HOME SOON STOP ADA", out)


class TearLineTests(unittest.TestCase):
    """One TEAR HERE line for every printout, switched off with [printer] tear_lines."""

    def tty(self, **kw):
        self.link = FakeLink()
        return Teletype(self.link, partial(BaudotCodec), **kw)

    def out(self):
        return BaudotCodec().decode(bytes(self.link.sent)).replace("\r", "")

    def test_tear_feeds_up_to_the_bar(self):
        tty = self.tty(tear_feed=3)
        tty.line("- 30 -")
        tty.tear()
        self.assertEqual(self.out().split("\n")[1:], ["", tear_line_72(), "", "", "", ""])

    def test_off_prints_none_and_feeds_only_what_a_program_asks(self):
        tty = self.tty(tear_lines=False)
        tty.line("- 30 -")
        tty.tear()
        tty.tear_top()
        self.assertEqual(self.out(), "- 30 -\n")
        tty.tear(2)
        self.assertEqual(self.out(), "- 30 -\n\n\n")

    def test_telex_and_telegram(self):
        from ttystation.telex import print_telex
        tty = self.tty()
        print_telex(tty, telex(1), "1234 MUSEUM SJ")
        self.assertIn("NNNN\n\n" + tear_line_72(), self.out())
        tty = self.tty(tear_lines=False)
        config = copy.deepcopy(DEFAULTS)
        config["station"]["cache_dir"] = self.enterContext(tempfile.TemporaryDirectory())
        from ttystation.programs.telegram import TelegramProgram
        link = KeyboardLink(["MOM", "HOME SOON.", "ADA"])
        TelegramProgram(config["telegram"], config, {}).run(
            Teletype(link, partial(BaudotCodec), tear_lines=False))
        self.assertNotIn("TEAR HERE", BaudotCodec().decode(bytes(link.sent)))


def tear_line_72():
    from ttystation.text import tear_line
    return tear_line(72)
