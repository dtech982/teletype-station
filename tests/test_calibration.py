"""Calibration steps, saving, and loading calibration.toml."""

import copy
import tempfile
import tomllib
import unittest
from functools import partial
from pathlib import Path

from ttystation.baudot import BaudotCodec
from ttystation.calibration import (Calibration, calibration_path, render_toml,
                                    startup_notice)
from ttystation.config import DEFAULTS, apply_calibration, load_config
from ttystation.terminal import Teletype


class ScriptLink:
    """A serial-like link: typed input comes from a queue, BREAK from a list."""
    echoes_input = False

    def __init__(self, reads=(), breaks=()):
        self.sent = bytearray()
        self.reads = list(reads)
        self.breaks = list(breaks)

    def write(self, data):
        self.sent += data

    def read(self, timeout):
        return self.reads.pop(0) if self.reads else b""

    def discard_input(self):
        pass

    def discard_output(self):
        pass

    def break_received(self):
        return self.breaks.pop(0) if self.breaks else False

    def close(self):
        pass


def typed(text):
    return BaudotCodec().encode(text + "\r")


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.config = copy.deepcopy(DEFAULTS)
        self.config["station"]["log_dir"] = str(self.dir / "logs")
        self.config["device"].update(mode="serial", port="/dev/test")
        self.opened = []

    def make(self, answers, link=None):
        link = link or ScriptLink()
        self.link = link
        answers = list(answers)
        self.said = []

        def open_tty(cfg):
            self.opened.append(cfg["device"]["baud"])
            p = cfg["printer"]
            return Teletype(link, partial(BaudotCodec, p["code"], p["unshift_on_space"]),
                            width=p["width"], cr_fill=p["cr_fill"])

        def ask(prompt):
            self.said.append(prompt)
            if not answers:
                raise AssertionError(f"unexpected question: {prompt}")
            return answers.pop(0)

        self.answers = answers
        return Calibration(self.config, open_tty, self.dir / "calibration.toml", ask=ask,
                           say=self.said.append, key_timeout=0.3, break_wait=0.3)

    def printed(self):
        return BaudotCodec().decode(bytes(self.link.sent))

    def test_full_run_measures_and_saves(self):
        link = ScriptLink(reads=[b"", typed("A"), typed("5"), typed("E" * 68)], breaks=[False, True])
        cal = self.make(["y", "28", "", "y", "2", "2", "68", "0", "n", "y", "7", "y"], link)
        self.assertTrue(cal.run(list(__import__("ttystation.calibration").calibration.STEPS)))
        self.assertEqual(self.answers, [])
        saved = tomllib.loads((self.dir / "calibration.toml").read_text())
        self.assertEqual(saved["calibration"]["model"], "MODEL 28")
        self.assertEqual(saved["calibration"]["port"], "/dev/test")
        self.assertEqual(saved["device"], {"baud": 45.45, "echo_input": True, "stop_on_break": True})
        self.assertEqual(saved["printer"], {"unshift_on_space": True, "code": "ita2",
                                            "width": 68, "cr_fill": 1})
        self.assertEqual(saved["photo"]["feed_lines"], 4)
        self.assertIn("CALIBRATED", self.printed())
        log = (self.dir / "logs" / "maintenance_log.csv").read_text()
        self.assertIn("calibrate:speed,PASS", log)

    def test_speed_tries_each_and_reopens_the_link(self):
        cal = self.make(["y", "n", "r", "y", "y"])
        cal.run(["speed"])
        self.assertEqual(self.opened, [45.45, 45.45, 50.0])
        self.assertEqual(cal.config["device"]["baud"], 50.0)
        self.assertEqual(self.printed().count("66 WPM THE QUICK"), 2)  # repeated once

    def test_no_clean_speed_stops_without_saving(self):
        cal = self.make(["y", "n", "n", "n", "n"])
        self.assertFalse(cal.run(["speed", "width"]))
        self.assertFalse((self.dir / "calibration.toml").exists())
        self.assertTrue(any("CALIBRATION STOPPED" in s for s in self.said))

    def test_ascii_model_stops(self):
        cal = self.make(["y", "Model 33"])
        self.assertFalse(cal.run(["model", "speed"]))
        self.assertTrue(any("8-level" in s for s in self.said))

    def test_silent_keyboard_is_reported(self):
        cal = self.make(["y", "y"])
        cal.run(["keyboard"])
        self.assertFalse(cal.keyboard_works)
        self.assertTrue(any("WARNING: the keyboard" in s for s in self.said))

    def test_wrong_letter_shows_codes(self):
        link = ScriptLink(reads=[b"", typed("B"), b"", b""])
        cal = self.make(["y", "y", "n"], link)
        cal.run(["keyboard"])
        self.assertTrue(any("Received 'B'   codes: LTRS XXXXX, B X..XX" in s for s in self.said))
        self.assertIn(("keyboard", "FAIL", "pressed A, received 'B'"), cal.log)

    def test_crfill_none_sets_most(self):
        cal = self.make(["y", "n", "y"])
        cal.run(["crfill"])
        self.assertEqual(cal.config["printer"]["cr_fill"], 3)
        self.assertEqual(self.printed().count("HHHHH FILL"), 4)

    def test_width_ruler_is_not_wrapped(self):
        cal = self.make(["y", "70", "y"])
        cal.run(["width"])
        self.assertIn("1234567890" * 8, self.printed())
        self.assertEqual(cal.tty.width, 70)

    def test_partial_run_keeps_earlier_results(self):
        self.make(["y", "70", "y"]).run(["width"])
        self.make(["y", "2", "y"]).run(["crfill"])
        saved = tomllib.loads((self.dir / "calibration.toml").read_text())
        self.assertEqual(saved["printer"], {"width": 70, "cr_fill": 2})
        self.assertEqual(saved["calibration"]["steps"], ["crfill", "width"])

    def test_not_saved_when_declined(self):
        self.make(["y", "70", "n"]).run(["width"])
        self.assertFalse((self.dir / "calibration.toml").exists())


class LoadingTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def test_render_round_trip(self):
        data = {"printer": {"width": 68, "code": "us", "flag": True},
                "calibration": {"date": "x", "steps": ["a", "b"], "model": 'MODEL "15"'}}
        self.assertEqual(tomllib.loads(render_toml(data)), data)

    def test_calibration_overrides_config(self):
        (self.dir / "config.toml").write_text('[printer]\nwidth = 72\n[device]\nmode = "serial"\nport = "A"\n')
        (self.dir / "calibration.toml").write_text(render_toml(
            {"calibration": {"date": "2026-12-04T05:00", "port": "A"}, "printer": {"width": 68}}))
        config, _ = load_config(str(self.dir / "config.toml"))
        self.assertEqual(config["printer"]["width"], 68)
        self.assertEqual(config["printer"]["code"], "us")
        self.assertIn("using", startup_notice(config, sim=False))
        config["device"]["port"] = "B"
        self.assertIn("now on B", startup_notice(config, sim=False))
        self.assertIsNone(startup_notice(config, sim=True))

    def test_uncalibrated_serial_gets_reminder(self):
        config = apply_calibration(copy.deepcopy(DEFAULTS), self.dir / "config.toml")
        config["device"]["mode"] = "serial"
        self.assertIn("not been calibrated", startup_notice(config, sim=False))

    def test_path_is_next_to_config(self):
        self.assertEqual(calibration_path(DEFAULTS, self.dir / "config.toml"), self.dir / "calibration.toml")


if __name__ == "__main__":
    unittest.main()
