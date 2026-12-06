"""Config checking, the TOML editor, doctor and the setup walkthrough."""

import copy
import json
import tempfile
import tomllib
import unittest
from functools import partial
from pathlib import Path
from unittest import mock

from ttystation.baudot import BaudotCodec
from ttystation.config import DEFAULTS, load_config
from ttystation.configcheck import check
from ttystation.doctor import FAIL, INFO, OK, WARN, check_machine, run_doctor
from ttystation.terminal import Teletype
from ttystation.tomledit import update_toml
from ttystation.wizard import Setup

from .test_calibration import ScriptLink


class ConfigCheckTests(unittest.TestCase):
    def problems(self, raw):
        return {(p.level, p.where): p.message for p in check(raw, DEFAULTS)}

    def test_clean_config_has_no_problems(self):
        self.assertEqual(self.problems({"printer": {"width": 68}, "about": {"year": 1943}}), {})

    def test_misspelling_gets_a_suggestion(self):
        found = self.problems({"printer": {"widht": 70}, "nwes": {}})
        self.assertIn("Did you mean printer.width?", found[("warning", "printer.widht")])
        self.assertIn("Did you mean news?", found[("warning", "nwes")])

    def test_wrong_kinds_are_errors(self):
        found = self.problems({"printer": {"width": "72", "cr_fill": 1.5}, "bell": {"enabled": "yes"},
                               "device": {"mode": "usb", "baud": 4545}})
        self.assertIn("a whole number", found[("error", "printer.width")])
        self.assertIn(("error", "printer.cr_fill"), found)
        self.assertIn("true or false", found[("error", "bell.enabled")])
        self.assertIn("'sim' or 'serial'", found[("error", "device.mode")])
        self.assertIn("from 10 to 1200", found[("error", "device.baud")])

    def test_numbers_where_sensible(self):
        self.assertEqual(self.problems({"weather": {"latitude": 40, "timeout": 2.5},
                                        "device": {"baud": 50}}), {})

    def test_feeds_need_name_and_url(self):
        found = self.problems({"news": {"feeds": [{"name": "X"}]}})
        self.assertIn(("error", "news.feeds[1]"), found)

    def test_errors_stop_loading_warnings_are_kept(self):
        folder = Path(tempfile.mkdtemp())
        bad = folder / "bad.toml"
        bad.write_text('[printer]\nwidth = "wide"\n')
        with self.assertRaises(SystemExit) as stop:
            load_config(str(bad))
        self.assertIn("printer.width", str(stop.exception))
        ok = folder / "ok.toml"
        ok.write_text("[printer]\nwidht = 70\n")
        config, _ = load_config(str(ok))
        self.assertEqual(config["printer"]["width"], 72)
        self.assertTrue(any("widht" in p for p in config["problems"]))

    def test_broken_file_explained(self):
        path = Path(tempfile.mkdtemp()) / "c.toml"
        path.write_text("[printer\nwidth = 70\n")
        with self.assertRaises(SystemExit) as stop:
            load_config(str(path))
        self.assertIn("has a mistake in it", str(stop.exception))


class TomlEditTests(unittest.TestCase):
    TEXT = ('# My station\n[device]\nmode = "sim"   # how it connects\nport = ""\n\n'
            '[[news.feeds]]\nname = "A"\nurl = "x"\n\n[relay]\n# keep secret\n')

    def test_changes_values_keeps_comments(self):
        out = update_toml(self.TEXT, {("device", "mode"): "serial", ("device", "port"): "COM3"})
        self.assertIn('mode = "serial"  # how it connects', out)
        self.assertIn('port = "COM3"', out)
        self.assertIn("# My station", out)

    def test_adds_missing_keys_and_sections(self):
        out = update_toml(self.TEXT, {("relay", "token"): "abc", ("photo", "wifi_name"): "GUEST",
                                      ("device", "baud"): 50.0})
        data = tomllib.loads(out)
        self.assertEqual(data["relay"]["token"], "abc")
        self.assertEqual(data["photo"]["wifi_name"], "GUEST")
        self.assertEqual(data["device"], {"mode": "sim", "port": "", "baud": 50.0})
        self.assertEqual(data["news"]["feeds"], [{"name": "A", "url": "x"}])

    def test_keys_in_arrays_of_tables_are_not_touched(self):
        out = update_toml(self.TEXT, {("news", "name"): "B"})
        self.assertEqual(tomllib.loads(out)["news"]["feeds"][0]["name"], "A")

    def test_quotes_are_escaped(self):
        out = update_toml("", {("station", "name"): 'THE "BIG" ONE'})
        self.assertEqual(tomllib.loads(out)["station"]["name"], 'THE "BIG" ONE')


class DoctorTests(unittest.TestCase):
    def machine(self, **device):
        config = copy.deepcopy(DEFAULTS)
        config["device"].update(mode="serial", **device)
        config["calibration"] = {}
        return config

    def test_missing_port_is_explained(self):
        results = check_machine(self.machine(port="/dev/cu.gone"), lambda: {"/dev/cu.other": ""},
                                lambda p, b: None)
        self.assertEqual(results[0].status, FAIL)
        self.assertIn("/dev/cu.other", results[0].what)

    def test_busy_port_and_calibration(self):
        config = self.machine(port="COM3")
        results = check_machine(config, lambda: {"COM3": "USB"}, lambda p, b: "COM3 is in use")
        self.assertEqual([r.status for r in results], [FAIL, WARN])
        config["calibration"] = {"port": "COM3", "date": "2026-12-04"}
        results = check_machine(config, lambda: {"COM3": "USB"}, lambda p, b: None)
        self.assertEqual([r.status for r in results], [OK, OK])

    def test_simulator_is_info(self):
        results = check_machine(copy.deepcopy(DEFAULTS), dict, lambda p, b: None)
        self.assertEqual(results[0].status, INFO)

    def test_exit_code_follows_failures(self):
        lines = []
        config = self.machine(port="")
        config["problems"] = []
        config["station"]["log_dir"] = config["station"]["cache_dir"] = tempfile.mkdtemp()
        config["web"]["enabled"] = False
        self.assertEqual(run_doctor(config, None, offline=True, out=lines.append), 1)
        self.assertTrue(any("No serial port set" in line for line in lines))


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.path = self.dir / "config.toml"
        self.link = ScriptLink()
        self.ports_seen = [{"/dev/cu.bluetooth": ""}, {"/dev/cu.bluetooth": "", "/dev/cu.usbserial-1": "FT232R"}]
        self.good_token = "GOOD-TOKEN-0123456789"

    def check_token(self, url, token):
        return "" if token == self.good_token else "the relay rejected the token"

    def make(self, answers, token="", places=None):
        answers = list(answers)
        self.said = []

        def ask(prompt):
            self.said.append(prompt)
            if not answers:
                raise AssertionError(f"unexpected question: {prompt}")
            return answers.pop(0)

        def ports():
            return self.ports_seen.pop(0) if len(self.ports_seen) > 1 else self.ports_seen[0]

        def open_tty(cfg):
            return Teletype(self.link, partial(BaudotCodec, cfg["printer"]["code"]))

        self.answers = answers
        return Setup(self.path, open_tty, ask=ask, say=self.said.append, secret=lambda p: token,
                     ports=ports, open_port=lambda p, b: None,
                     find_place=lambda town: places or [], sleep=lambda s: None,
                     check_token=self.check_token)

    def saved(self):
        return tomllib.loads(self.path.read_text())

    def test_without_machine_sets_up_simulator(self):
        wizard = self.make(["n", "MUSEUM STATION", "tty-1", "", "", "n"])
        self.assertFalse(wizard.run())
        data = self.saved()
        self.assertEqual(data["device"]["mode"], "sim")
        self.assertEqual(data["station"]["name"], "MUSEUM STATION")
        self.assertEqual(data["station"]["operator_code"], "TTY1")  # what a Teletype can type
        self.assertIn("STATION READY", BaudotCodec().decode(bytes(self.link.sent)))
        self.assertFalse((self.dir / ".setup-progress.json").exists())

    def test_finds_the_port_that_appears(self):
        places = [{"name": "Boston", "region": "Massachusetts", "country": "US",
                   "latitude": 42.3584, "longitude": -71.0598}]
        wizard = self.make(["y", "y", "", "", "", "", "Boston", "1", "GUEST"], token=self.good_token, places=places)
        with mock.patch.object(Setup, "step_calibrate"), mock.patch.object(Setup, "step_test"), \
                mock.patch.object(Setup, "step_ready"):
            wizard.run()
        data = self.saved()
        self.assertEqual(data["device"]["mode"], "serial")
        self.assertEqual(data["device"]["port"], "/dev/cu.usbserial-1")
        self.assertEqual(data["weather"]["place"], "BOSTON, MASSACHUSETTS")
        self.assertEqual(data["photo"]["wifi_name"], "GUEST")
        self.assertEqual(data["relay"]["token"], self.good_token)
        self.assertTrue(any("Found it: /dev/cu.usbserial-1" in s for s in self.said))

    def test_existing_settings_and_comments_survive(self):
        self.good_token = "keep"
        self.path.write_text('# my notes\n[relay]\ntoken = "keep"   # secret\n')
        wizard = self.make(["n", "", "", "", "", "n"])
        wizard.run()
        text = self.path.read_text()
        self.assertIn("# my notes", text)
        self.assertEqual(self.saved()["relay"]["token"], "keep")
        self.assertIn("token = \"keep\"", (self.dir / "config.toml.bak").read_text())

    def test_pause_and_continue(self):
        wizard = self.make(["n", "A STATION", "", "", ""])  # runs out of answers in ready
        with self.assertRaises(AssertionError):
            wizard.run()
        progress = json.loads((self.dir / ".setup-progress.json").read_text())
        self.assertIn("save", progress["done"])
        wizard = self.make(["c", "n"])  # continue: only the ready step is left
        wizard.run()
        self.assertEqual(self.saved()["station"]["name"], "A STATION")

    def test_unsaved_answers_are_asked_again(self):
        (self.dir / ".setup-progress.json").write_text(
            json.dumps({"done": ["check", "safety", "port", "details"], "machine": False}))
        wizard = self.make(["c", "B STATION", "", "", "", "n"])  # details asked again
        wizard.run()
        self.assertEqual(self.saved()["station"]["name"], "B STATION")

    def token_step(self, pasted, existing="", problem=None):
        wizard = self.make([])
        wizard.config = copy.deepcopy(DEFAULTS)
        wizard.config["relay"]["token"] = existing
        wizard.updates = {}
        pasted = list(pasted)
        wizard._secret = lambda prompt: pasted.pop(0) if pasted else ""
        if problem is not None:
            wizard.check_token = lambda url, token: problem
        wizard.ask_token()
        return wizard.updates.get(("relay", "token")), "\n".join(self.said)

    def test_pasted_command_is_not_taken_for_a_token(self):
        saved, said = self.token_step(["cd ~/TeletypeStation", self.good_token])
        self.assertEqual(saved, self.good_token)
        self.assertIn("does not look like the token", said)
        self.assertIn("The relay accepts the token.", said)

    def test_rejected_token_is_asked_again(self):
        saved, said = self.token_step(["WRONG-TOKEN-0123456789", "", ])
        self.assertIsNone(saved)
        self.assertIn("The relay rejects that token", said)

    def test_existing_token_is_checked_before_keeping(self):
        saved, said = self.token_step([], existing=self.good_token)
        self.assertIsNone(saved)
        self.assertIn("the relay accepts it", said)
        saved, said = self.token_step([self.good_token], existing="cd ~/TeletypeStation")
        self.assertEqual(saved, self.good_token)
        self.assertIn("does not work: the relay rejects it", said)

    def test_token_saved_when_it_cannot_be_checked(self):
        saved, said = self.token_step([self.good_token], problem="the relay could not be reached (offline)")
        self.assertEqual(saved, self.good_token)
        self.assertIn("Could not check the token now", said)

    def test_damaged_config_can_be_set_aside(self):
        self.path.write_text("[printer\n")
        wizard = self.make(["y", "n", "", "", "", "", "n"])
        wizard.run()
        self.assertTrue((self.dir / "config.toml.broken").exists())
        self.assertEqual(self.saved()["device"]["mode"], "sim")


if __name__ == "__main__":
    unittest.main()


class TeletypeDoctorTests(unittest.TestCase):
    """DOCTOR typed at the main menu: the same checks, printed on paper."""

    def run_doctor_on_paper(self, groups, **config_changes):
        from ttystation.station import Station
        from .test_core import FakeLink
        config = copy.deepcopy(DEFAULTS)
        for key, value in config_changes.items():
            section, name = key.split("__")
            config[section][name] = value
        link = FakeLink()
        tty = Teletype(link, partial(BaudotCodec))
        with mock.patch("ttystation.doctor.sections", lambda *a, **k: groups), \
                mock.patch("ttystation.station.DOT_SECONDS", 0.05):
            Station(tty, config, []).doctor()
        return BaudotCodec().decode(bytes(link.sent))

    def test_only_what_needs_attention_is_printed(self):
        from ttystation.doctor import Result
        out = self.run_doctor_on_paper([
            ("Software", lambda: [Result(OK, "Python fine"), Result(OK, "pyserial installed")]),
            ("Internet", lambda: [Result(WARN, "Weather service does not answer", "Check the internet."),
                                  Result(INFO, "No relay token", "Optional: set relay.token.")]),
        ])
        self.assertIn("STATION CHECK: SOFTWARE, INTERNET.", out)
        self.assertNotIn("PYTHON FINE", out)
        self.assertIn("WORTH A LOOK: WEATHER SERVICE DOES NOT ANSWER.\r\n  TO FIX: CHECK THE INTERNET.", out)
        self.assertIn("NOTE: NO RELAY TOKEN.\r\n  OPTIONAL: SET RELAY.TOKEN.", out)
        self.assertIn("2 CHECKS PASSED.\r\nWORKING, WITH 1 THING(S) WORTH A LOOK.", out)
        self.assertIn("\a", out)  # the bell: something to look at

    def test_all_good_is_quiet(self):
        from ttystation.doctor import Result
        out = self.run_doctor_on_paper([("Software", lambda: [Result(OK, "fine")])])
        self.assertIn("1 CHECKS PASSED.\r\nEVERYTHING LOOKS GOOD.", out)
        self.assertNotIn("\a", out)

    def test_slow_checks_print_dots_and_broken_ones_are_reported(self):
        import time

        def slow():
            time.sleep(0.3)
            return []

        def broken():
            raise RuntimeError("boom")
        out = self.run_doctor_on_paper([("Internet", slow), ("Settings", broken)])
        self.assertIn("INTERNET., SETTINGS", out)  # a dot while it waited
        self.assertIn("WORTH A LOOK: THE SETTINGS CHECK DID NOT FINISH (BOOM).", out)

    def test_running_station_checks(self):
        from ttystation.doctor import check_running_machine, check_running_web, sections
        config = copy.deepcopy(DEFAULTS)
        config["device"].update(mode="serial", port="/dev/cu.usbserial-1")
        config["calibration"] = {"port": "/dev/cu.usbserial-1", "date": "2026-12-05"}
        self.assertEqual([r.status for r in check_running_machine(config)], [OK, OK])
        self.assertEqual(check_running_web(config)[0].status, WARN)  # page did not start
        config["runtime"] = {"photo_url": "http://192.168.1.20:8080"}
        self.assertEqual(check_running_web(config)[0].status, OK)
        groups = dict(sections(config, None, offline=True, open_port=lambda *a: self.fail("port opened"),
                               in_station=True))
        self.assertEqual(groups["Teletype"]()[0].what, "Teletype connected on /dev/cu.usbserial-1")
