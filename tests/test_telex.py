"""The telex network: the exchange, a station's client, directory and
mailroom, and the TELEX menu program."""

import copy
import json
import tempfile
import unittest
from datetime import datetime
from functools import partial
from pathlib import Path

from ttystation.baudot import BaudotCodec
from ttystation.config import DEFAULTS, load_config
from ttystation.exchange import Exchange, clean_message, default_answerback, normal_number
from ttystation.jobs import JobError
from ttystation.programs.telex import TelexProgram, directory_line
from ttystation.ratelimit import MemoryStore
from ttystation.telex import Directory, Mailroom, Received, TelexClient, TelexError, show_number
from ttystation.terminal import Teletype

from .test_core import FakeLink, KeyboardLink
from .test_relay import OWNER, TOKEN, RelayServer, dead_url

KEY_A, KEY_B, KEY_C = "a" * 24, "b" * 24, "c" * 24


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


# ── The exchange ─────────────────────────────────────────────────────────────

class ExchangeTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.ex = Exchange(MemoryStore(self.clock), self.clock)
        self.a = self.join("910", KEY_A, name="MUSEUM OF FLIGHT", place="SEATTLE, WASH.")
        self.b = self.join("710", KEY_B, name="WORKSHOP", place="BOSTON")

    def join(self, area, key, ip="1.1.1.1", **profile):
        return self.ex.handle({"action": "join", "area": area, "key": key, **profile}, {}, ip, TOKEN)

    def act(self, who, key, **data):
        return self.ex.handle(data, {"x-telex-number": who["number"], "authorization": f"Bearer {key}"},
                              "1.1.1.1", TOKEN)

    def status(self, fn, *args, **kw):
        with self.assertRaises(JobError) as caught:
            fn(*args, **kw)
        return caught.exception.status

    def send(self, who, key, to, text="HELLO"):
        return self.act(who, key, action="send", to=to["number"], text=text)

    def test_numbers_and_answerbacks(self):
        self.assertRegex(self.a["number"], r"^910\d{4}$")
        figures = self.a["number"][3:]
        self.assertEqual(self.a["answerback"], f"{figures} MUSEUM SEA")
        self.assertNotIn("key_hash", self.a)
        self.assertEqual(self.status(self.join, "999", KEY_C), 400)
        self.assertEqual(self.status(self.join, "910", "short"), 400)
        # An answerback always starts with the station's own figures.
        me = self.act(self.a, KEY_A, action="profile", answerback="0001 WHITE HOUSE")
        self.assertEqual(me["answerback"], f"{figures} 0001 WHITE HOUSE"[:20])
        self.assertEqual(default_answerback("9104271", "TTY CLUB", ""), "4271 TTY CLUB")
        self.assertEqual(default_answerback("9104271", "SUPERCALIFRAGILISTIC", "X"), "4271 SUPERCALIFRAG X")

    def test_login(self):
        self.assertEqual(self.status(self.act, self.a, KEY_B, action="whoami"), 401)
        self.assertEqual(self.status(self.act, {"number": "1234567"}, KEY_A, action="whoami"), 401)
        self.assertEqual(self.act(self.a, KEY_A, action="whoami")["number"], self.a["number"])
        self.assertEqual(self.status(self.act, self.a, KEY_A, action="dance"), 400)
        self.assertNotIn(KEY_A, json.dumps(self.ex.store._data))  # only its fingerprint is kept

    def test_dial(self):
        far = self.act(self.a, KEY_A, action="dial", number=show_number(self.b["number"]))
        self.assertEqual((far["answerback"], far["state"]), (self.b["answerback"], "offline"))
        self.act(self.b, KEY_B, action="inbox", after=0)
        self.assertEqual(self.act(self.a, KEY_A, action="dial", number=self.b["number"])["state"], "online")
        self.act(self.b, KEY_B, action="inbox", after=0, absent=True)
        self.assertEqual(self.act(self.a, KEY_A, action="dial", number=self.b["number"])["state"], "absent")
        unused = "7100000" if self.b["number"] != "7100000" else "7100001"
        self.assertEqual(self.act(self.a, KEY_A, action="dial", number=unused), {"signal": "NP"})
        self.assertEqual(self.status(self.act, self.a, KEY_A, action="dial", number=self.a["number"]), 400)
        self.assertEqual(self.status(self.act, self.a, KEY_A, action="dial", number="12"), 400)

    def test_send_inbox_delivered_receipt(self):
        sent = self.send(self.a, KEY_A, self.b, "Come to the show.\nANN\n\n")
        self.assertEqual((sent["number"], sent["state"]), (1, "offline"))
        item = self.act(self.b, KEY_B, action="inbox", after=0)["items"][0]
        self.assertEqual((item["from"], item["from_answerback"], item["text"]),
                         (self.a["number"], self.a["answerback"], "COME TO THE SHOW.\nANN"))
        self.act(self.b, KEY_B, action="delivered", number=1)
        self.assertEqual(self.act(self.b, KEY_B, action="inbox", after=0)["items"], [])
        receipt = self.act(self.a, KEY_A, action="inbox", after=0)["items"][0]
        self.assertEqual((receipt["type"], receipt["to"], receipt["about"], receipt["to_answerback"]),
                         ("receipt", self.b["number"], 1, self.b["answerback"]))
        self.act(self.b, KEY_B, action="delivered", number=1)  # twice: nothing more
        self.assertEqual(self.act(self.a, KEY_A, action="inbox", after=0)["latest"], 1)
        self.assertEqual(self.status(self.send, self.a, KEY_A, self.b, "~~"), 400)

    def test_messages_expire(self):
        self.send(self.a, KEY_A, self.b)
        self.clock.now += 8 * 86400
        self.assertEqual(self.act(self.b, KEY_B, action="inbox", after=0)["items"], [])

    def test_strangers_get_two_a_day_until_answered(self):
        self.send(self.a, KEY_A, self.b)
        self.send(self.a, KEY_A, self.b)
        self.assertEqual(self.status(self.send, self.a, KEY_A, self.b), 429)
        self.assertEqual(self.status(self.act, self.a, KEY_A, action="dial", number=self.b["number"]), 429)
        self.send(self.b, KEY_B, self.a)  # B writes back: A is no longer a stranger to B
        self.send(self.a, KEY_A, self.b)
        self.clock.now += 86400
        self.send(self.a, KEY_A, self.b)

    def test_known_and_approved_only(self):
        c = self.join("310", KEY_C)
        self.act(self.b, KEY_B, action="profile", accept="known")
        self.assertEqual(self.send(self.a, KEY_A, self.b), {"signal": "NA"})
        self.assertEqual(self.act(self.a, KEY_A, action="dial", number=self.b["number"]), {"signal": "NA"})
        self.send(self.b, KEY_B, self.a)
        self.assertEqual(self.send(self.a, KEY_A, self.b)["number"], 1)  # B wrote to A: known
        self.act(self.b, KEY_B, action="profile", accept="approved", approved=[show_number(c["number"])])
        self.assertEqual(self.send(self.a, KEY_A, self.b), {"signal": "NA"})
        self.assertEqual(self.send(c, KEY_C, self.b)["number"], 2)

    def test_blocked_senders_are_dropped_in_silence(self):
        self.act(self.b, KEY_B, action="profile", block=[self.a["number"]])
        sent = self.send(self.a, KEY_A, self.b)
        self.assertEqual(sent["number"], 1)  # looks sent...
        self.assertEqual(self.act(self.b, KEY_B, action="inbox", after=0)["items"], [])  # ...but is not

    def test_enquiry_finds_listed_stations_only(self):
        found = self.act(self.b, KEY_B, action="enquiry", query="seattle museum")["stations"]
        self.assertEqual([s["number"] for s in found], [self.a["number"]])
        self.act(self.a, KEY_A, action="profile", listed=False)
        self.assertEqual(self.act(self.b, KEY_B, action="enquiry", query="SEATTLE")["stations"], [])
        self.assertEqual(self.status(self.act, self.b, KEY_B, action="enquiry", query="A"), 400)
        # Unlisted, it can still be dialed by those who have the number.
        self.assertIn("answerback", self.act(self.b, KEY_B, action="dial", number=self.a["number"]))

    def test_status_of_a_directory(self):
        got = self.act(self.a, KEY_A, action="status", numbers=[self.b["number"], "7000000", "junk"])
        self.assertEqual(list(got["stations"]), [self.b["number"]])

    def test_join_limit(self):
        for _ in range(3):
            self.join("910", KEY_C)
        self.assertEqual(self.status(self.join, "910", KEY_C), 429)

    def test_owner_removes_a_station(self):
        remove = {"action": "remove", "number": self.b["number"]}
        self.assertEqual(self.status(self.ex.handle, remove, {"authorization": "Bearer x"}, "ip", TOKEN), 401)
        # A station's own key is no owner's token, and with no owner token set, no one removes.
        self.assertEqual(self.status(self.ex.handle, remove, {"authorization": f"Bearer {KEY_A}"},
                                     "ip", TOKEN), 401)
        self.assertEqual(self.status(self.ex.handle, remove, {"authorization": "Bearer "}, "ip", None), 403)
        self.assertEqual(self.status(self.ex.handle, remove, {"authorization": "Bearer "}, "ip", ""), 403)
        self.ex.handle(remove, {"authorization": f"Bearer {TOKEN}"}, "ip", TOKEN)
        self.assertEqual(self.status(self.act, self.b, KEY_B, action="whoami"), 401)
        self.assertEqual(self.send(self.a, KEY_A, self.b), {"signal": "NP"})
        self.assertEqual(self.act(self.a, KEY_A, action="enquiry", query="BOSTON")["stations"], [])

    def test_a_station_leaves_with_its_own_key(self):
        self.assertEqual(self.status(self.act, self.b, KEY_A, action="leave"), 401)  # not its key
        self.assertEqual(self.act(self.b, KEY_B, action="leave"), {"ok": True, "removed": self.b["number"]})
        self.assertEqual(self.status(self.act, self.b, KEY_B, action="whoami"), 401)
        self.assertEqual(self.send(self.a, KEY_A, self.b), {"signal": "NP"})
        self.assertTrue(self.ex.store.get(f"tty:telex:banned:{self.b['number']}"))  # retired
        self.assertEqual(self.act(self.a, KEY_A, action="whoami")["number"], self.a["number"])

    def test_guessing_the_owner_token_is_limited(self):
        remove = {"action": "remove", "number": self.b["number"]}
        for _ in range(20):
            self.status(self.ex.handle, remove, {"authorization": "Bearer guess"}, "9.9.9.9", TOKEN)
        self.assertEqual(self.status(self.ex.handle, remove, {"authorization": f"Bearer {TOKEN}"},
                                     "9.9.9.9", TOKEN), 429)

    def test_text_rules(self):
        self.assertEqual(clean_message("\n hi;  there \n\nBYE~\n\n"), "HI THERE\n\nBYE")
        self.assertEqual(normal_number("910-4271"), "9104271")
        self.assertIsNone(normal_number("91042"))


# ── A station's client, against a real local exchange ────────────────────────

class ClientTests(unittest.TestCase):
    def test_two_stations_over_http(self):
        with RelayServer() as server:
            a, b = TelexClient(server.url), TelexClient(server.url)
            joined = a.join("910", {"name": "MUSEUM", "place": "SEATTLE"})
            self.assertEqual((a.number, a.key), (joined["number"], joined["key"]))
            b.join("710", {"name": "WORKSHOP"})
            self.assertEqual(a.dial(b.number)["answerback"], b.answerback)
            self.assertEqual(a.send(b.number, "HELLO")["number"], 1)
            self.assertEqual(b.inbox(0)["items"][0]["text"], "HELLO")
            b.delivered(1)
            self.assertEqual(a.inbox(0)["items"][0]["type"], "receipt")
            self.assertEqual(b.enquiry("SEATTLE")[0]["number"], a.number)
            with self.assertRaises(TelexError):  # the relay token is not the owner's token
                a.remove(b.number, TOKEN)
            self.assertEqual(a.remove(b.number, OWNER)["removed"], b.number)
            with self.assertRaises(TelexError) as caught:
                b.whoami()
            self.assertEqual(caught.exception.status, 401)

    def test_unreachable(self):
        with self.assertRaises(TelexError) as caught:
            TelexClient(dead_url(), "9104271", KEY_A, timeout=2).whoami()
        self.assertIsNone(caught.exception.status)


# ── Configuration ────────────────────────────────────────────────────────────

class ConfigTests(unittest.TestCase):
    def test_modules_import_on_their_own(self):
        import subprocess
        import sys
        for module in ("ttystation.telex", "ttystation.programs.telex", "ttystation.exchange"):
            result = subprocess.run([sys.executable, "-c", f"import {module}"], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_joining_adds_telex_and_its_answerback(self):
        from ttystation.config import telex_answerback
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.toml"
            path.write_text('[telex]\nnumber = "910 4271"\nkey = "k"\nanswerback = "4271 MUSEUM SEA"\n')
            config, _ = load_config(str(path))
            self.assertIn("telex", config["station"]["programs"])
            self.assertEqual(telex_answerback(config), "4271 MUSEUM SEA")
            self.assertEqual(config["telex"]["directory_file"], str(Path(folder).resolve() / "telex-directory.json"))
            self.assertEqual(TelexClient.from_config(config).number, "9104271")
        self.assertNotIn("telex", DEFAULTS["station"]["programs"])
        self.assertIsNone(TelexClient.from_config(copy.deepcopy(DEFAULTS)))


# ── The station's own directory ──────────────────────────────────────────────

class DirectoryTests(unittest.TestCase):
    def test_met_note_remove_and_kept(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "dir.json"
            clock = Clock()
            d = Directory(path, clock)
            d.met("9104271", "4271 MUSEUM SEA")
            clock.now += 10
            d.met("7101234", "1234 WORKSHOP BOS")
            self.assertTrue(d.note("9104271", "AUNT RUTH"))
            self.assertFalse(d.note("3100000", "X"))
            d.update({"9104271": {"answerback": "4271 FLIGHT MUSEUM", "state": "online"}})
            again = Directory(path)
            self.assertEqual([n for n, _ in again.listing()], ["7101234", "9104271"])  # newest first
            entry = again.entries["9104271"]
            self.assertEqual((entry["answerback"], entry["note"]), ("4271 FLIGHT MUSEUM", "AUNT RUTH"))
            self.assertTrue(again.remove("7101234"))
            self.assertFalse(again.remove("7101234"))

    def test_directory_line(self):
        entry = {"answerback": "4271 MUSEUM SEA", "note": "AUNT RUTH",
                 "last": datetime(2026, 12, 5, 9, 0).timestamp()}
        line = directory_line("9104271", entry, {"state": "online"})
        self.assertEqual(line, "910 4271  4271 MUSEUM SEA       DEC 5   ON LINE  (AUNT RUTH)")
        self.assertNotIn("AUNT", directory_line("9104271", entry, None, width=40))


# ── The mailroom: what arrives, printed ──────────────────────────────────────

class FakeClient:
    number, answerback = "7101234", "1234 WORKSHOP BOS"

    def __init__(self, items=()):
        self.items = list(items)
        self.fail = None
        self.confirmed, self.absent, self.profiles = [], [], []

    def profile(self, settings):
        self.profiles.append(settings)
        return {"answerback": self.answerback}

    def inbox(self, after, absent=False):
        if self.fail:
            raise self.fail
        self.absent.append(absent)
        items = [i for i in self.items if i["number"] > after][:10]
        return {"latest": max([i["number"] for i in self.items], default=0), "items": items}

    def delivered(self, number, receipt=True):
        self.confirmed.append((number, receipt))


def telex(number, sender="9104271", text="COME TO THE SHOW SATURDAY.\nANN"):
    return {"type": "message", "number": number, "from": sender, "from_answerback": "4271 MUSEUM SEA",
            "to": "7101234", "to_answerback": "1234 WORKSHOP BOS", "text": text,
            "sent": datetime(2026, 12, 5, 9, 15).timestamp()}


class ReceivedTests(unittest.TestCase):
    """Copies of printed telexes, for the operator to print again."""

    def make(self, items=(), **settings):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = copy.deepcopy(DEFAULTS)
        self.config["telex"].update(settings)
        self.config["station"]["cache_dir"] = str(self.folder)
        self.now = [datetime(2026, 12, 5, 14, 30).timestamp()]
        self.received = Received(self.folder / "received.json", self.config, clock=lambda: self.now[0])
        self.link = FakeLink()
        self.tty = Teletype(self.link, partial(BaudotCodec))
        mail = Mailroom(self.config, FakeClient(items), Directory(self.folder / "dir.json"),
                        received=self.received)
        mail.fetch()
        mail.run(self.tty, 0)
        return mail

    def test_printed_telexes_are_kept_receipts_and_blocked_ones_not(self):
        receipt = {"type": "receipt", "number": 3, "to": "9104271", "about": 12, "printed": 1.0}
        self.make([telex(1), telex(2, sender="3105555"), receipt], block=["310 5555"])
        copies = self.received.items()
        self.assertEqual([c["number"] for c in copies], [1])
        self.assertEqual(copies[0]["text"], "COME TO THE SHOW SATURDAY.\nANN")
        path = self.folder / "received.json"
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)  # this user's eyes only
        again = Received(path, self.config, clock=lambda: self.now[0])  # after a restart
        self.assertEqual([c["number"] for c in again.items()], [1])

    def test_only_the_last_ones_and_only_so_long(self):
        self.make([telex(n) for n in range(1, 6)], keep=3, keep_days=2)
        self.assertEqual([c["number"] for c in self.received.items()], [5, 4, 3])
        self.now[0] += 3 * 86400
        self.assertEqual(self.received.items(), [])
        self.assertFalse((self.folder / "received.json").exists())

    def test_keep_none(self):
        self.make([telex(1)], keep=0)
        self.assertEqual(self.received.items(), [])
        self.assertFalse((self.folder / "received.json").exists())

    def test_a_damaged_file_is_not_trusted(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "received.json"
        good = {**telex(4), "printed_here": datetime(2026, 12, 5).timestamp()}
        path.write_text(json.dumps([good, {**good, "text": "\a\a\a"}, {"type": "message"}, "junk",
                                    {**telex(5), "text": "RING\aBELL", "printed_here": good["printed_here"]}]))
        config = copy.deepcopy(DEFAULTS)
        kept = Received(path, config, clock=lambda: datetime(2026, 12, 6).timestamp()).items()
        self.assertEqual([c["number"] for c in kept], [5, 4])
        self.assertNotIn("\a", json.dumps(kept))


class MailroomTests(unittest.TestCase):
    def make(self, items=(), at=datetime(2026, 12, 5, 14, 30), **settings):
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.config = copy.deepcopy(DEFAULTS)
        self.config["telex"].update(settings)
        self.config["station"]["cache_dir"] = self.folder
        self.client = FakeClient(items)
        self.directory = Directory(Path(self.folder) / "dir.json")
        self.when = at
        self.link = FakeLink()
        self.tty = Teletype(self.link, partial(BaudotCodec))
        return Mailroom(self.config, self.client, self.directory, now=lambda: self.when)

    def out(self):
        return BaudotCodec().decode(bytes(self.link.sent))

    def test_prints_a_telex_and_confirms(self):
        mail = self.make([telex(7)])
        mail.fetch()
        self.assertTrue(mail.run(self.tty, 0))
        self.assertIn("\a"
                      "ZCZC 0007  SAT DEC 5 2026 9:15 AM\r\n"
                      "FROM 910 4271  4271 MUSEUM SEA\r\n"
                      "TO   710 1234  1234 WORKSHOP BOS\r\n\r\n"
                      "COME TO THE SHOW SATURDAY.\r\nANN\r\n\r\nNNNN", self.out())
        self.assertEqual(self.client.confirmed, [(7, True)])
        self.assertEqual(self.directory.entries["9104271"]["answerback"], "4271 MUSEUM SEA")
        self.assertEqual(self.client.profiles[0]["accept"], "open")  # settings sent on start
        self.assertFalse(mail.run(self.tty, 0))

    def test_receipt(self):
        mail = self.make([{"type": "receipt", "number": 3, "to": "9104271",
                           "to_answerback": "4271 MUSEUM SEA", "about": 12,
                           "printed": datetime(2026, 12, 5, 10, 0).timestamp()}])
        mail.fetch()
        mail.run(self.tty, 0)
        self.assertIn("DELIVERED: YOUR TELEX 0012 TO 910 4271 4271 MUSEUM SEA PRINTED THERE",
                      self.out().replace("\r\n", " "))
        self.assertEqual(self.client.confirmed, [(3, False)])

    def test_blocked_sender(self):
        mail = self.make([telex(1, sender="3105555"), telex(2)], block=["310 5555"])
        mail.fetch()
        mail.run(self.tty, 0)
        self.assertEqual(self.out().count("ZCZC"), 1)
        self.assertEqual(self.client.confirmed, [(1, False), (2, True)])

    def test_quiet_hours_hold_telexes_and_say_absent(self):
        mail = self.make([telex(1)], at=datetime(2026, 12, 5, 23, 0), quiet_hours="22:00-07:00")
        mail.fetch()
        self.assertEqual(self.client.absent, [True])
        self.assertFalse(mail.run(self.tty, 0))
        self.when = datetime(2026, 12, 6, 7, 30)
        self.assertTrue(mail.run(self.tty, 0))

    def test_backlog_and_restart(self):
        mail = self.make([telex(n) for n in range(1, 26)])
        mail.fetch()
        mail.run(self.tty, 0)
        self.assertEqual(self.out().count("NNNN"), 25)
        again = Mailroom(self.config, self.client, now=lambda: self.when)
        self.assertEqual(again._after, 25)

    def test_problem_is_reported(self):
        mail = self.make()
        self.client.fail = TelexError("no", 401)
        mail.fetch()
        self.assertIn("does not recognize", mail.problem)


# ── The TELEX menu ───────────────────────────────────────────────────────────

class FakeExchange:
    number, answerback = "7101234", "1234 WORKSHOP BOS"

    def __init__(self):
        self.sent = []
        self.state = "online"

    def dial(self, number):
        if number == "3100000":
            return {"signal": "NP"}
        if number == "3101111":
            return {"signal": "NA"}
        if number == "3102222":
            raise TelexError("the exchange could not be reached (refused)")
        return {"number": number, "answerback": "4271 MUSEUM SEA", "state": self.state}

    def send(self, to, text):
        self.sent.append((to, text))
        return {"to": to, "answerback": "4271 MUSEUM SEA", "number": 4, "state": self.state}

    def status(self, numbers):
        return {n: {"answerback": "4271 FLIGHT MUSEUM", "state": "online"} for n in numbers if n == "9104271"}

    def enquiry(self, query):
        return [{"number": "9104271", "answerback": "4271 MUSEUM SEA", "name": "MUSEUM OF FLIGHT",
                 "place": "SEATTLE", "state": "online"}]


class TelexProgramTests(unittest.TestCase):
    def run_program(self, typed, joined=True):
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        config = copy.deepcopy(DEFAULTS)
        self.exchange = FakeExchange()
        self.directory = Directory(Path(self.folder) / "dir.json")
        services = {"telex": self.exchange, "telex_directory": self.directory} if joined else {}
        link = KeyboardLink(typed)
        TelexProgram({}, config, services).run(Teletype(link, partial(BaudotCodec)))
        return BaudotCodec().decode(bytes(link.sent))

    def test_send(self):
        out = self.run_program(["S", "9104", "910 4271", "COME SATURDAY.", "ANN", ""])
        self.assertIn("TELEX  710 1234  1234 WORKSHOP BOS", out)
        self.assertIn("A TELEX NUMBER IS 7 FIGURES", out)
        self.assertIn("NUMBER TO DIAL: \r\n4271 MUSEUM SEA\r\n", out)  # their answerback first
        self.assertIn("\r\n1234 WORKSHOP BOS\r\nSENT AS TELEX 0004. IT IS PRINTING THERE NOW.", out)
        self.assertEqual(self.exchange.sent, [("9104271", "COME SATURDAY.\nANN")])
        self.assertIn("9104271", self.directory.entries)

    def test_signals_and_trouble(self):
        self.assertIn("NP  NO SUCH NUMBER.", self.run_program(["S", "3100000"]))
        self.assertIn("NA  THAT STATION DOES NOT ACCEPT", self.run_program(["S", "3101111"]))
        self.assertIn("CANNOT BE REACHED", self.run_program(["S", "3102222"]))
        self.assertIn("OWN NUMBER", self.run_program(["S", "7101234"]))
        self.assertEqual(self.exchange.sent, [])

    def test_off_line_and_cancel(self):
        out = self.run_program(["S", "9104271", ""])
        self.assertIn("NOTHING TYPED. TELEX CANCELLED.", out)

    def test_directory_to_read_and_dial(self):
        out = self.run_program(["D"])
        self.assertIn("THE DIRECTORY IS EMPTY", out)
        self.directory.met("9104271", "4271 MUSEUM SEA")
        self.directory.note("9104271", "AUNT RUTH")
        link = KeyboardLink(["D", "910 4271", "HI", ""])
        program = TelexProgram({}, copy.deepcopy(DEFAULTS),
                               {"telex": self.exchange, "telex_directory": self.directory})
        program.run(Teletype(link, partial(BaudotCodec)))
        out = BaudotCodec().decode(bytes(link.sent))
        self.assertIn("DIRECTORY  1 STATION\r\n910 4271  4271 FLIGHT MUSEUM", out)  # as it is now
        self.assertIn("ON LINE  (AUNT RUTH)", out)
        self.assertEqual(self.exchange.sent, [("9104271", "HI")])
        self.assertNotIn("AUNT", json.dumps(self.exchange.sent))  # notes stay here

    def test_enquiry_then_dial(self):
        out = self.run_program(["E", "SEATTLE", "9104271", "HI", ""])
        self.assertIn("910 4271  MUSEUM OF FLIGHT, SEATTLE  ON LINE", out)
        self.assertEqual(self.exchange.sent, [("9104271", "HI")])

    def test_guide(self):
        out = self.run_program(["H"])
        for part in ("HOW THE TELEX NETWORK WORKS", "ANSWERBACK:", "NP   NO SUCH NUMBER", "ZCZC AND NNNN:"):
            self.assertIn(part, out)

    def test_not_joined(self):
        out = self.run_program(["H"], joined=False)
        self.assertIn("NOT ON THE TELEX NETWORK YET", out)
        self.assertIn("JOIN IT IN SETTINGS, OR ON THE COMPUTER", " ".join(out.split()))
        self.assertIn("HOW THE TELEX NETWORK WORKS", out)


if __name__ == "__main__":
    unittest.main()
