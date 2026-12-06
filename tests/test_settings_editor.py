"""Everything else in SETTINGS at the Teletype, the machine-settings trial,
and the hardening against what visitors and other stations can send."""

import json
import tempfile
import tomllib
import unittest
from functools import partial
from pathlib import Path
from unittest import mock

from ttystation import trial
from ttystation.baudot import BaudotCodec
from ttystation.config import load_config
from ttystation.exchange import Exchange
from ttystation.jobs import JobError
from ttystation.programs import build_menu, load_programs
from ttystation.ratelimit import MemoryStore
from ttystation.settings_editor import Spec, parse_value
from ttystation.station import Station
from ttystation.telex import checked_item
from ttystation.terminal import MAX_INPUT, Teletype
from ttystation.tomledit import replace_array_tables, update_toml
from ttystation.update import RestartRequested

from .test_core import FakeLink, KeyboardLink

CONFIG = '''[station]
operator_code = "tty1"
[relay]
token = "secret-Token-123"
'''


class Base(unittest.TestCase):
    def setUp(self):
        # Questions give up quickly once the script of typed answers runs out.
        for target in ("ttystation.settings_editor.TIMEOUT", "ttystation.settings.TIMEOUT"):
            patcher = mock.patch(target, 0.3)
            patcher.start()
            self.addCleanup(patcher.stop)

    def make(self, typed, text=CONFIG, calibration=None):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.folder / "config.toml"
        self.path.write_text(text)
        if calibration:
            (self.folder / "calibration.toml").write_text(calibration)
        self.config, _ = load_config(str(self.path))
        self.config["runtime"] = {"config_path": self.path}
        programs = load_programs(self.config, {})
        self.link = KeyboardLink(["TTY1", *typed])
        self.tty = Teletype(self.link, partial(BaudotCodec))
        self.station = Station(self.tty, self.config, programs, build_menu(self.config, programs))
        return self.station

    def settings(self, typed, **kw):
        self.make(typed, **kw).operator("SETTINGS")
        return self.out()

    def out(self):
        return BaudotCodec().decode(bytes(self.link.sent))

    def saved(self, name="config.toml"):
        return tomllib.loads((self.folder / name).read_text())


class AllSettingsTests(Base):
    def test_a_number_within_its_limits(self):
        out = self.settings(["S", "PRINTER", "1", "500", "68", "NO", "", "", ""])
        self.assertIn("NEW VALUE, 20 TO 132", out)
        self.assertIn("NOT ALLOWED HERE", out)
        self.assertEqual(self.saved()["printer"]["width"], 68)
        self.assertIn("TAKES EFFECT WHEN THE STATION RESTARTS", out)

    def test_what_calibration_measured_is_changed_in_its_file(self):
        self.settings(["S", "PRINTER", "1", "68", "NO", "", "", ""],
                      calibration="[printer]\nwidth = 70\n")
        self.assertEqual(self.saved("calibration.toml")["printer"]["width"], 68)
        self.assertNotIn("printer", self.saved())
        self.assertEqual(load_config(str(self.path))[0]["printer"]["width"], 68)

    def test_choices_yes_no_and_addresses(self):
        self.settings(["S", "WEB", "2", "2", "NO", "4", "HTTPS://MY.STATION.ORG/", "NO",
                       "1", "N", "NO", "", "", ""])
        web = self.saved()["web"]
        self.assertEqual((web["host"], web["public_url"], web["enabled"]),
                         ("0.0.0.0", "https://my.station.org/", False))

    def test_live_settings_need_no_restart(self):
        out = self.settings(["S", "STATION", "1", "MUSEUM OF FLIGHT", "", "", ""])
        self.assertIn("TAKES EFFECT AT ONCE", out)
        self.assertEqual(self.config["station"]["name"], "MUSEUM OF FLIGHT")

    def test_secrets_are_never_printed_and_files_never_moved(self):
        out = self.settings(["S", "STATION", "3", "8", "", "RELAY", "3", "YES", "", "", "", ""])
        self.assertIn("OPERATOR-CODE - SET", out)
        self.assertNotIn("TTY1\r", out.split("SETTINGS", 1)[1])
        self.assertIn("SET ON THE COMPUTER ONLY", out)
        self.assertIn("THE FILE LOCATIONS ARE CHANGED ON THE COMPUTER ONLY", out)
        self.assertNotIn("SECRET-TOKEN", out)
        self.assertEqual(self.saved()["relay"]["token"], "")  # cleared, never typed

    def test_lists(self):
        self.settings(["S", "HANGMAN", "2", "A", "TELE TYPE", "A", "BAUDOT", "R", "1", "", "", "", ""])
        self.assertEqual(self.saved()["hangman"]["words"], ["BAUDOT"])

    def test_rules(self):
        self.assertIsNone(parse_value(Spec("url"), "FILE:///ETC/PASSWD"))
        self.assertIsNone(parse_value(Spec("url"), "HTTPS://A.ORG/\"; RM -RF"))
        self.assertEqual(parse_value(Spec("time"), "930"), "09:30")
        self.assertIsNone(parse_value(Spec("int", 1, 10), "1E9"))
        self.assertEqual(parse_value(Spec("text", length=5), "ABCDEFGH"), "ABCDE")


class MachineTrialTests(Base):
    def test_a_machine_change_is_tried(self):
        with self.assertRaises(RestartRequested):
            self.settings(["S", "PRINTER", "2", "2", "YES"])
        self.assertTrue(trial.pending(self.config))
        self.assertEqual(self.saved()["printer"]["code"], "ita2")
        # After the restart nobody can answer: the old settings come back.
        link = FakeLink()
        self.assertFalse(trial.confirm(Teletype(link, partial(BaudotCodec)), self.config, seconds=0.2))
        self.assertNotIn("printer", self.saved())
        self.assertFalse(trial.pending(self.config))

    def test_ok_keeps_it(self):
        with self.assertRaises(RestartRequested):
            self.settings(["S", "DEVICE", "8", "Y", "YES"])
        tty = Teletype(KeyboardLink(["OK"]), partial(BaudotCodec))
        self.assertTrue(trial.confirm(tty, self.config, seconds=5))
        self.assertTrue(self.saved()["device"]["stop_on_break"])
        self.assertFalse(trial.pending(self.config))


class ProgramsTests(Base):
    def keys(self):
        return [e.key for e in self.station.entries]

    def test_switch_a_program_off(self):
        self.settings(["P", "5", "", "", ""])  # 5: hangman (registry order)
        self.assertNotIn("hangman", self.saved()["station"]["programs"])

    def test_menu_order_and_submenus(self):
        self.settings(["P", "M", "O", "1", "3", "X", "H", "", "", "", ""])
        menu = self.saved()["station"]["menu"]
        self.assertEqual(menu[2], "about")
        self.assertIn("hangman", menu)
        self.assertIn("H", self.keys())

    def test_a_menu_with_two_entries_on_one_letter_is_refused(self):
        out = self.settings(["P", "M", "X", "P", "", "", "", ""])  # photo (P) beside the P submenu
        self.assertIn("TWO ENTRIES WOULD SHARE A LETTER", out)


class WireAndPlaceTests(Base):
    def test_add_a_wire_from_the_list(self):
        from ttystation.programs.news import Story
        with mock.patch("ttystation.programs.news.fetch_feed", return_value=[Story("ROCKET FLIES", "")]):
            out = self.settings(["N", "A", "1", "R", "1", "", "", ""])
        self.assertIn("IT WORKS: 1 STORIES, THE LATEST: ROCKET FLIES", out)
        names = [f["name"] for f in self.saved()["news"]["feeds"]]
        self.assertEqual(names[-1], "SPACE - NASA")
        self.assertNotIn("WORLD NEWS - BBC", names)

    def test_weather_place(self):
        found = [{"name": "Boston", "region": "Massachusetts", "country": "US",
                  "latitude": 42.3584, "longitude": -71.0598}]
        with mock.patch("ttystation.wizard.geocode", return_value=found):
            self.settings(["W", "BOSTON", "1", "", ""])
        self.assertEqual(self.saved()["weather"]["place"], "BOSTON, MASSACHUSETTS")


class LogTests(Base):
    def test_the_log_hides_secrets(self):
        station = self.make(["G", "", ""])
        log_dir = Path(self.config["station"]["log_dir"])
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / "station.log").write_text("token secret-Token-123 used\nAuthorization: Bearer abc\n")
        station.operator("SETTINGS")
        out = self.out()
        self.assertIn("TOKEN (HIDDEN) USED", out)
        self.assertIn("BEARER (HIDDEN)", out)
        self.assertNotIn("SECRET-TOKEN", out)


class CalibrationAtTheTeletypeTests(Base):
    def test_width_measured_on_paper(self):
        with self.assertRaises(RestartRequested):
            self.settings(["M", "C", "4", "68", "Y"])
        self.assertEqual(self.saved("calibration.toml")["printer"]["width"], 68)
        self.assertTrue(trial.pending(self.config))
        self.assertIn("LAST CLEAN COLUMN", self.out())


class TomlTests(unittest.TestCase):
    def test_multi_line_values_and_tables(self):
        text = 'menu = [\n  "a",\n  { key = "G", title = "X", programs = ["b"] },\n]\n[s]\nx = 1\n'
        text = "[station]\n" + text
        out = update_toml(text, {("station", "menu"): ["about"]})
        self.assertEqual(tomllib.loads(out)["station"]["menu"], ["about"])
        self.assertEqual(tomllib.loads(out)["s"]["x"], 1)
        feeds = [{"name": "A", "url": "https://a/"}]
        out = replace_array_tables("[x]\ny = 1\n[[news.feeds]]\nname = \"B\"\nurl = \"u\"\n", "news.feeds", feeds)
        self.assertEqual(tomllib.loads(out)["news"]["feeds"], feeds)


class HardeningTests(unittest.TestCase):
    def test_bells_and_returns_from_outside_do_not_reach_the_paper(self):
        link = FakeLink()
        Teletype(link, partial(BaudotCodec)).paragraph("BREAKING\a\a\a NEWS\rOVER")
        out = BaudotCodec().decode(bytes(link.sent))
        self.assertNotIn("\a", out)
        self.assertIn("BREAKING NEWS OVER", " ".join(out.split()))

    def test_a_very_long_typed_line_is_cut(self):
        tty = Teletype(KeyboardLink(["A" * 2000]), partial(BaudotCodec))
        self.assertEqual(len(tty.read_line("? ", timeout=5)), MAX_INPUT)

    def test_items_from_the_exchange_are_checked(self):
        good = {"type": "message", "number": 3, "from": "9104271", "to": "7101234",
                "text": "HI\a THERE\r", "from_answerback": "4271 A\x05B", "sent": 1.8e9}
        item = checked_item(good)
        self.assertEqual((item["text"], item["from_answerback"]), ("HI THERE", "4271 AB"))
        for bad in (None, [], {"type": "message"}, {**good, "number": "3"}, {**good, "from": "X"},
                    {**good, "text": 5}, {"type": "receipt", "number": 1, "to": "9104271", "about": "x"},
                    {**good, "type": "rm -rf"}):
            self.assertIsNone(checked_item(bad))

    def test_wrong_logins_are_limited_per_address(self):
        ex = Exchange(MemoryStore())
        headers = {"x-telex-number": "9104271", "authorization": "Bearer " + "x" * 24}
        for _ in range(20):
            with self.assertRaises(JobError):
                ex.handle({"action": "whoami"}, headers, "6.6.6.6", "T")
        with self.assertRaises(JobError) as caught:
            ex.handle({"action": "whoami"}, headers, "6.6.6.6", "T")
        self.assertEqual(caught.exception.status, 429)
        with self.assertRaises(JobError) as caught:  # another address is not affected
            ex.handle({"action": "whoami"}, headers, "7.7.7.7", "T")
        self.assertEqual(caught.exception.status, 401)

    def test_a_damaged_directory_file_is_survived(self):
        from ttystation.telex import Directory
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "d.json"
            path.write_text(json.dumps({"9104271": "junk", "../x": {}, "7101234": {"note": 5, "last": "x"}}))
            d = Directory(path)
            self.assertEqual(list(d.entries), ["7101234"])
            self.assertEqual(d.listing()[0][1]["note"], "")


if __name__ == "__main__":
    unittest.main()
