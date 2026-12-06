"""Force stop, photo job board, photo program and web API."""

import tempfile
import threading
import time
import unittest
from unittest import mock

from ttystation.baudot import CR, LF, LTRS, BaudotCodec
from ttystation.jobs import (CODE_ALPHABET, CODE_LENGTH, JobBoard, JobError, Limits,
                             generate_code, print_codes, validate_art)
from ttystation.programs.base import Program
from ttystation.programs.photo import PhotoProgram, short_url
from ttystation.station import Station
from ttystation.terminal import STOP_CHUNK, PrintStopped, Teletype

try:
    from fastapi.testclient import TestClient

    from ttystation.webserver import MAX_BODY, create_app
    HAVE_WEB = True
except ImportError:  # web extra (fastapi, httpx) not installed
    HAVE_WEB = False


class Link:
    """Records output. Optionally slow, or calls a hook after each write."""
    echoes_input = False

    def __init__(self, delay=0.0, on_write=None, incoming=None):
        self.sent = bytearray()
        self.delay = delay
        self.on_write = on_write
        self.incoming = list(incoming or [])
        self.discarded = 0
        self.breaks = False

    def write(self, data):
        self.sent += data
        if self.on_write:
            self.on_write(self)
        if self.delay:
            time.sleep(self.delay)

    def read(self, timeout):
        if self.incoming:
            item = self.incoming.pop(0)
            if isinstance(item, BaseException):
                raise item
            return BaudotCodec().encode(item + "\r")
        time.sleep(min(timeout, 0.01))
        return b""

    def discard_input(self):
        pass

    def discard_output(self):
        self.discarded += 1

    def break_received(self):
        return self.breaks

    def close(self):
        pass


def make_tty(link, **kw):
    return Teletype(link, BaudotCodec, width=72, **kw)


def text_of(link):
    return BaudotCodec().decode(bytes(link.sent)).replace("\r", "")


CONFIG = {"station": {"name": "TEST STATION"}, "printer": {"code": "us"}}


# ── Force stop ───────────────────────────────────────────────────────────────

class StopTests(unittest.TestCase):
    def test_stop_interrupts_a_long_write(self):
        def stop_after_three(link):
            if len(link.sent) >= 3 * STOP_CHUNK:
                tty.stop.request("test")
        link = Link(on_write=stop_after_three)
        tty = make_tty(link)
        with self.assertRaises(PrintStopped) as caught:
            tty.write("X" * 500)
        self.assertEqual(caught.exception.reason, "test")
        self.assertEqual(len(link.sent), 3 * STOP_CHUNK)  # stopped within one chunk

    def test_recover_leaves_margin_and_letters(self):
        link = Link()
        tty = make_tty(link)
        tty.write("12345")  # machine now in figures shift, mid-line
        tty.stop.request("test")
        with self.assertRaises(PrintStopped):
            tty.write("MORE")
        before = len(link.sent)
        tty.recover()
        self.assertFalse(tty.stop.requested)
        self.assertEqual(link.discarded, 1)
        self.assertEqual(tty.column, 0)
        after = bytes(link.sent[before:])
        self.assertEqual(after[:3], bytes([CR, LF, LTRS]))  # new line, letters shift
        self.assertIn("--- PRINTING STOPPED ---", text_of(link))
        tty.write("A")
        self.assertTrue(text_of(link).endswith("A"))

    def test_break_key_stops_when_enabled(self):
        link = Link()
        link.breaks = True
        with self.assertRaises(PrintStopped) as caught:
            make_tty(link, stop_on_break=True).write("HELLO")
        self.assertIn("BREAK", caught.exception.reason)
        make_tty(link, stop_on_break=False).write("HELLO")  # ignored when off

    def test_station_returns_to_menu_after_stop(self):
        class Endless(Program):
            key, title = "E", "ENDLESS"

            def run(self, tty):
                while True:
                    tty.write("PRINTING ")

        link = Link(delay=0.001)
        tty = make_tty(link)
        station = Station(tty, CONFIG, [Endless({}, CONFIG)])
        threading.Timer(0.05, tty.stop.request, args=("operator",)).start()
        with mock.patch("sys.stderr"):
            station.run_program(station.programs[0])  # returns instead of raising
        self.assertIn("PRINTING STOPPED", text_of(link))

    def test_ctrl_c_in_program_returns_to_menu(self):
        class Interrupted(Program):
            key, title = "I", "INTERRUPTED"

            def run(self, tty):
                tty.write("SOME TEXT")
                raise KeyboardInterrupt

        link = Link()
        tty = make_tty(link)
        station = Station(tty, CONFIG, [Interrupted({}, CONFIG)])
        with mock.patch("sys.stderr"):
            station.run_program(station.programs[0])
        self.assertIn("PRINTING STOPPED", text_of(link))

    def test_ctrl_c_at_menu_quits(self):
        link = Link(incoming=[KeyboardInterrupt()])
        station = Station(make_tty(link), CONFIG, [])
        with self.assertRaises(KeyboardInterrupt):
            station.run()

    def test_stale_stop_does_not_hit_next_program(self):
        class Short(Program):
            key, title = "S", "SHORT"

            def run(self, tty):
                tty.line("DONE")

        link = Link()
        tty = make_tty(link)
        tty.stop.request("left over")
        Station(tty, CONFIG, []).run_program(Short({}, CONFIG))
        self.assertNotIn("STOPPED", text_of(link))

    def test_diagnostics_stop_is_logged(self):
        from ttystation.diagnostics import run_diagnostics

        pressed = []

        def interrupt(link):
            if len(link.sent) > 40 and not pressed:  # Ctrl+C once, partway in
                pressed.append(True)
                raise KeyboardInterrupt
        link = Link(on_write=interrupt)
        with tempfile.TemporaryDirectory() as tmp:
            config = {"printer": {"code": "us"}, "device": {"port": ""},
                      "station": {"log_dir": tmp}}
            with mock.patch("builtins.print"):
                results = run_diagnostics(make_tty(link), config, ["ryry", "fox", "letters"], ask=False)
            with open(f"{tmp}/maintenance_log.csv") as fh:
                log = fh.read()
        self.assertEqual(results[-1][1], "STOPPED")
        self.assertLess(len(results), 3)  # the rest did not run
        self.assertIn("STOPPED", log)


# ── Codes and validation ─────────────────────────────────────────────────────

class CodeTests(unittest.TestCase):
    def test_alphabet_has_no_look_alikes(self):
        for c in "O0I1L":
            self.assertNotIn(c, CODE_ALPHABET)

    def test_codes_use_alphabet(self):
        for _ in range(300):
            code = generate_code()
            self.assertEqual(len(code), CODE_LENGTH)
            self.assertTrue(set(code) <= set(CODE_ALPHABET))

    def test_codes_avoid_taken(self):
        with mock.patch("ttystation.jobs.secrets.choice", side_effect=list("AAAAAAAABBBB")):
            self.assertEqual(generate_code({"AAAA"}), "BBBB")


class ValidationTests(unittest.TestCase):
    limits = Limits(max_cols=10, max_lines=3, max_seconds=60)

    def test_cleans_up(self):
        self.assertEqual(validate_art("\n  AB  \n\nC.D   \n\n", self.limits), ["  AB", "", "C.D"])

    def test_rejections(self):
        cases = {
            "": "empty",
            "   \n  ": "empty",
            "X" * 11: "11 characters wide",
            "A\nB\nC\nD": "4 lines",
            "A*B": "cannot print",
            "abc": "cannot print",
            "A\rB": "cannot print",
            "A\aB": "cannot print",
        }
        for text, message in cases.items():
            with self.subTest(text=text), self.assertRaises(JobError) as caught:
                validate_art(text, self.limits)
            self.assertEqual(caught.exception.status, 400)
            self.assertIn(message, caught.exception.message)
        with self.assertRaises(JobError):
            validate_art(123, self.limits)

    def test_time_limit(self):
        limits = Limits(max_cols=72, max_lines=80, max_seconds=5)
        with self.assertRaises(JobError) as caught:
            validate_art("M" * 72, limits)
        self.assertIn("minutes to print", caught.exception.message)

    def test_print_codes_count_shifts(self):
        # LTRS A B CR LF LTRS
        self.assertEqual(print_codes(["AB"]), 6)
        # LTRS A FIGS 1 CR LF LTRS
        self.assertEqual(print_codes(["A1"]), 7)
        # Spaces need no shift; second line starts in letters after the fill
        self.assertEqual(print_codes(["A B", "C"]), 1 + 3 + 3 + 1 + 3)


# ── Job board ────────────────────────────────────────────────────────────────

class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class JobBoardTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.board = JobBoard(Limits(), clock=self.clock)

    def test_submit_and_wait(self):
        code = self.board.issue(600)
        seconds = self.board.submit(code.lower(), "HELLO\nWORLD")  # case does not matter
        self.assertGreater(seconds, 0)
        self.assertEqual(self.board.wait(code), ("job", ["HELLO", "WORLD"]))

    def test_unknown_code(self):
        with self.assertRaises(JobError) as caught:
            self.board.submit("ZZZZ", "HELLO")
        self.assertEqual(caught.exception.status, 404)

    def test_bad_art_does_not_use_the_code(self):
        code = self.board.issue(600)
        with self.assertRaises(JobError):
            self.board.submit(code, "hello")
        self.board.submit(code, "HELLO")

    def test_code_works_once(self):
        code = self.board.issue(600)
        self.board.submit(code, "HELLO")
        with self.assertRaises(JobError) as caught:
            self.board.submit(code, "AGAIN")
        self.assertEqual(caught.exception.status, 409)

    def test_expiry(self):
        code = self.board.issue(600)
        self.clock.now += 601
        self.assertEqual(self.board.status(code), "expired")
        with self.assertRaises(JobError) as caught:
            self.board.submit(code, "HELLO")
        self.assertEqual(caught.exception.status, 404)
        self.assertEqual(self.board.wait(code, poll=0), ("expired", []))

    def test_wait_receives_job_from_another_thread(self):
        code = self.board.issue(600)
        threading.Timer(0.05, self.board.submit, args=(code, "LATE")).start()
        self.assertEqual(self.board.wait(code, poll=1.0), ("job", ["LATE"]))

    def test_cancel_while_waiting(self):
        code = self.board.issue(600)
        self.assertEqual(self.board.stop(code), "cancelled")
        self.assertEqual(self.board.wait(code), ("cancelled", []))
        with self.assertRaises(JobError):
            self.board.submit(code, "HELLO")

    def test_stop_while_printing(self):
        code = self.board.issue(600)
        self.board.submit(code, "HELLO")
        self.board.start_printing(code)
        reasons = []
        self.board.stop_printing = reasons.append
        self.assertEqual(self.board.stop(code), "stopping")
        self.assertEqual(len(reasons), 1)
        self.assertIn(code, reasons[0])

    def test_stop_needs_the_right_code(self):
        self.board.issue(600)
        with self.assertRaises(JobError):
            self.board.stop("ZZZZ")

    def test_wait_runs_the_stop_check(self):
        code = self.board.issue(600)

        def check():
            raise PrintStopped("operator")
        with self.assertRaises(PrintStopped):
            self.board.wait(code, check=check)


# ── Photo program ────────────────────────────────────────────────────────────

def submit_when_waiting(board, text, then=None):
    """Background visitor: waits for the program's code, then sends text."""
    def visitor():
        for _ in range(200):
            codes = [c for c, t in board._tickets.items() if t.state == "waiting"]
            if codes:
                board.submit(codes[0], text)
                if then:
                    then(codes[0])
                return
            time.sleep(0.01)
    threading.Thread(target=visitor, daemon=True).start()


class PhotoProgramTests(unittest.TestCase):
    settings = {"wait_minutes": 10, "feed_lines": 2}

    def make(self, board):
        return PhotoProgram(self.settings, CONFIG, {"jobs": board, "url": "http://localhost:8080"})

    def test_prints_code_header_art_footer(self):
        board = JobBoard()
        link = Link()
        submit_when_waiting(board, "  //\n /  /\n/----/")
        self.make(board).run(make_tty(link))
        out = text_of(link)
        self.assertIn("    LOCALHOST:8080\n", out)
        self.assertNotIn("HTTP", out)
        self.assertIn("CODE  ", out)
        self.assertIn("TEST STATION", out)
        self.assertIn(" /  /", out)
        self.assertIn("PRINTED BY TELETYPE.\n\n- - - - - - - - - - - - - - - TEAR HERE", out)
        # one ring when the photo arrives, two when it is ready to tear off
        self.assertIn("\aPHOTO RECEIVED", out)
        self.assertTrue(out.rstrip("\n").endswith("\a\a"))
        code = next(iter(board._tickets))
        self.assertEqual(board.status(code), "done")

    def test_stop_button_stops_printing(self):
        board = JobBoard()
        link = Link(delay=0.002)
        tty = make_tty(link)

        def press_stop(code):
            for _ in range(500):
                if board.status(code) == "printing":
                    board.stop(code)
                    return
                time.sleep(0.005)
        submit_when_waiting(board, "\n".join(["M" * 72] * 40), then=press_stop)
        program = self.make(board)
        with mock.patch("sys.stderr"):
            Station(tty, CONFIG, [program]).run_program(program)
        out = text_of(link)
        self.assertIn("PRINTING STOPPED", out)
        self.assertLess(out.count("M" * 72), 40)
        self.assertEqual(board.status(next(iter(board._tickets))), "stopped")

    def test_cancel_from_page_returns_to_menu(self):
        board = JobBoard()
        link = Link()

        def cancel():
            for _ in range(200):
                codes = list(board._tickets)
                if codes:
                    board.stop(codes[0])
                    return
                time.sleep(0.01)
        threading.Thread(target=cancel, daemon=True).start()
        self.make(board).run(make_tty(link))
        self.assertIn("CANCELLED", text_of(link))

    def test_short_url(self):
        self.assertEqual(short_url("http://localhost:8080"), "LOCALHOST:8080")
        self.assertEqual(short_url("https://tty.example.com/"), "TTY.EXAMPLE.COM")
        self.assertEqual(short_url("192.168.1.20:8080"), "192.168.1.20:8080")

    def test_without_web_extra(self):
        link = Link()
        PhotoProgram(self.settings, CONFIG).run(make_tty(link))
        self.assertIn("NOT AVAILABLE", text_of(link))


# ── Web API ──────────────────────────────────────────────────────────────────

@unittest.skipUnless(HAVE_WEB, "web extra not installed: pip install -e '.[web,test]'")
class WebTests(unittest.TestCase):
    def setUp(self):
        self.board = JobBoard()
        self.client = TestClient(create_app(self.board))

    def test_page_and_files(self):
        self.assertIn("Send to Teletype", self.client.get("/").text)
        for path in ("/artyping.js", "/utils.js", "/teletype.js", "/artyping.css"):
            self.assertEqual(self.client.get(path).status_code, 200, path)

    def test_info(self):
        info = self.client.get("/api/info").json()
        self.assertEqual(info["max_cols"], 72)
        self.assertIn("#", info["charset"])
        self.assertNotIn("a", info["charset"])

    def test_job_flow(self):
        code = self.board.issue(600)
        res = self.client.post("/api/jobs", json={"code": code, "text": "HELLO"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["status"], "accepted")
        self.assertEqual(self.client.get(f"/api/jobs/{code}").json()["status"], "ready")
        self.assertEqual(self.client.post("/api/stop", json={"code": code}).json()["status"], "cancelled")

    def test_rejections(self):
        code = self.board.issue(600)
        self.assertEqual(self.client.post("/api/jobs", json={"code": "ZZZZ", "text": "HI"}).status_code, 404)
        self.assertEqual(self.client.post("/api/jobs", json={"code": code, "text": "hi"}).status_code, 400)
        self.assertEqual(self.client.post("/api/jobs", content=b"not json").status_code, 400)
        big = {"code": code, "text": "A" * (MAX_BODY + 1)}
        self.assertEqual(self.client.post("/api/jobs", json=big).status_code, 413)
        self.assertEqual(self.client.get("/api/jobs/ZZZZ").status_code, 404)
        self.assertEqual(self.client.post("/api/stop", json={"code": "ZZZZ"}).status_code, 404)
        # The code survived the bad attempts
        self.assertEqual(self.client.post("/api/jobs", json={"code": code, "text": "HI"}).status_code, 200)


if __name__ == "__main__":
    unittest.main()
