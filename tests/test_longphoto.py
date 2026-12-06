"""Long prints: the 30-minute ceiling, per-code limits, and LONGPHOTO."""

import copy
import unittest
from functools import partial
from unittest import mock

from ttystation.baudot import BaudotCodec
from ttystation.config import DEFAULTS
from ttystation.configcheck import check
from ttystation.jobs import MAX_PRINT_MINUTES, JobBoard, JobError, Limits
from ttystation.programs.photo import PhotoProgram
from ttystation.ratelimit import MemoryStore
from ttystation.relay_server import Relay
from ttystation.station import Station
from ttystation.terminal import Teletype

from .test_core import KeyboardLink
from .test_photo import HAVE_WEB, Link, make_tty, submit_when_waiting, text_of

# About 20 minutes of printing, 100 lines: too long and too tall for a visitor's code.
TWENTY_MINUTES = "\n".join(["M" * 70] * 100)
SETTINGS = {"wait_minutes": 10, "feed_lines": 2, "long_minutes": 30, "long_lines": 240}
CONFIG = {"station": {"name": "TEST STATION"}, "printer": {"code": "us"}}


class CeilingTests(unittest.TestCase):
    def test_limits_never_pass_30_minutes(self):
        self.assertEqual(Limits(max_seconds=3 * 3600).max_seconds, MAX_PRINT_MINUTES * 60)
        self.assertEqual(Limits(max_lines=10_000).max_lines, 400)
        self.assertEqual(Limits(max_seconds=300).max_seconds, 300)

    def test_settings_above_the_ceiling_are_errors(self):
        found = {p.where: p.level for p in check({"photo": {"max_minutes": 45, "long_minutes": 60}},
                                                 DEFAULTS)}
        self.assertEqual(found, {"photo.max_minutes": "error", "photo.long_minutes": "error"})


class PerCodeLimitTests(unittest.TestCase):
    def test_local_board_uses_each_codes_limits(self):
        board = JobBoard()
        normal = board.issue(600)
        long = board.issue(600, Limits(max_lines=240, max_seconds=1800))
        with self.assertRaises(JobError):
            board.submit(normal, TWENTY_MINUTES)
        self.assertGreater(board.submit(long, TWENTY_MINUTES), 15 * 60)
        self.assertEqual(board.limits_for(long.lower()).max_seconds, 1800)
        self.assertEqual(board.limits_for(normal).max_seconds, 600)

    def test_relay_tells_the_page_each_codes_limits(self):
        relay = Relay(MemoryStore())
        relay.station({"action": "register", "code": "K7HX", "ttl": 600,
                       "limits": {"max_seconds": 7200, "max_lines": 240}})  # asks for 2 hours
        info = relay.info("ip", "k7hx")
        self.assertEqual((info["max_seconds"], info["max_lines"]), (1800, 240))  # capped at 30 min
        self.assertEqual(relay.info()["max_seconds"], 600)  # no code: the defaults
        with self.assertRaises(JobError):
            relay.info("ip", "ZZZZ")
        self.assertEqual(relay.submit("ip", "K7HX", TWENTY_MINUTES)["status"], "accepted")

    @unittest.skipUnless(HAVE_WEB, "web extra not installed")
    def test_local_page_info_for_a_code(self):
        from fastapi.testclient import TestClient

        from ttystation.webserver import create_app
        board = JobBoard()
        client = TestClient(create_app(board))
        code = board.issue(600, Limits(max_seconds=1800, max_lines=240))
        self.assertEqual(client.get(f"/api/info?code={code}").json()["max_seconds"], 1800)
        self.assertEqual(client.get("/api/info").json()["max_seconds"], 600)
        self.assertEqual(client.get("/api/info?code=ZZZZ").status_code, 404)


class LongPhotoTests(unittest.TestCase):
    def test_long_code_prints_a_long_picture(self):
        board = JobBoard()
        link = Link()
        submit_when_waiting(board, TWENTY_MINUTES)
        PhotoProgram(SETTINGS, CONFIG, {"jobs": board, "url": "http://localhost:8080"}).run(
            make_tty(link), long=True)
        out = text_of(link)
        self.assertIn("LONG PRINT: THIS CODE ALLOWS UP TO 30 MINUTES.", out)
        self.assertEqual(out.count("M" * 70), 100)

    def run_menu(self, typed, operator_code=""):
        from ttystation.programs import build_menu, load_programs
        config = copy.deepcopy(DEFAULTS)
        config["station"]["operator_code"] = operator_code
        programs = load_programs(config)
        link = KeyboardLink(typed)
        tty = Teletype(link, partial(BaudotCodec))
        original = tty.read_line

        def read_line(*args, **kwargs):
            if not link.lines:
                raise EOFError
            return original(*args, **kwargs)
        tty.read_line = read_line
        self.runs = []
        with mock.patch.object(PhotoProgram, "run", lambda p, t, long=False: self.runs.append(long)):
            with self.assertRaises(EOFError):
                Station(tty, config, programs, build_menu(config, programs)).run()
        return BaudotCodec().decode(bytes(link.sent))

    def test_longphoto_command(self):
        self.run_menu(["LONG PHOTO"])
        self.assertEqual(self.runs, [True])

    def test_longphoto_needs_the_operator_code(self):
        out = self.run_menu(["LONGPHOTO", "GUESS"], operator_code="TTY1")
        self.assertEqual(self.runs, [])
        self.assertIn("NOT UNDERSTOOD.", out)
        self.run_menu(["LONGPHOTO", "TTY1"], operator_code="TTY1")
        self.assertEqual(self.runs, [True])

    def test_visitors_photo_is_not_long(self):
        self.run_menu(["P", "P"])
        self.assertEqual(self.runs, [False])


if __name__ == "__main__":
    unittest.main()
