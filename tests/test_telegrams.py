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
        self.assertEqual(self.web("telegram_status", ref=ref)["state"], "waiting")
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
        self.assertIn("  G  WEB TELEGRAMS: ON, 2 WAITING", out)
        self.assertIn("  A  WAITING FOR THE OPERATOR: 2", out)
        self.assertIn("TO MARGARET: HAPPY BIRTHDAY. SEE YOU SATURDAY. FROM DIMA", out)
        self.assertIn("T E L E G R A M", out)
        self.assertIn("DECLINED.", out)
        self.assertEqual(self.client.reports, [("K7Q4MX2P", "printed"), ("AAAABBBB", "declined")])
        self.assertEqual(self.held.items(), [])

    def test_switches_and_words(self):
        station = self.make(["TTY1", "T", "G", "O", "F", "W", "DARN HECK", "", "", "", ""])
        station.operator("SETTINGS")
        import tomllib
        saved = tomllib.loads(self.path.read_text())["telegram"]
        self.assertEqual((saved["web"], saved["filter"], saved["filter_words"]),
                         (False, False, ["DARN", "HECK"]))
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
