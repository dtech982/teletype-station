"""News: headlines first, saved copies when the wire is down, download limits."""

import copy
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from ttystation.baudot import BaudotCodec
from ttystation.config import DEFAULTS
from ttystation.net import FetchError, fetch
from ttystation.programs import news
from ttystation.programs.news import NewsProgram, Story, cache_file, load_stories, save_stories
from ttystation.terminal import PrintStopped, Teletype

from .test_core import KeyboardLink

STORIES = [Story(f"HEADLINE {chr(65 + i)}", f"SUMMARY OF STORY {chr(65 + i)}.") for i in range(9)]
TWO_WIRES = [{"name": "TEST WIRE", "url": "https://example.test/rss"},
             {"name": "OTHER WIRE", "url": "https://example.test/other"}]


class NewsProgramTests(unittest.TestCase):
    def setUp(self):
        self.config = copy.deepcopy(DEFAULTS)
        self.config["station"]["cache_dir"] = tempfile.mkdtemp()
        self.settings = self.config["news"]
        self.settings["feeds"] = list(TWO_WIRES)

    def run_news(self, typed, fetched=STORIES):
        link = KeyboardLink(typed)
        tty = Teletype(link, partial(BaudotCodec))
        if isinstance(fetched, Exception):
            patch = mock.patch.object(news, "fetch_feed", side_effect=fetched)
        else:
            patch = mock.patch.object(news, "fetch_feed", return_value=list(fetched))
        with patch:
            NewsProgram(self.settings, self.config).run(tty)
        return BaudotCodec().decode(bytes(link.sent)).replace("\r", "")

    def test_six_full_stories_after_the_stop_hint(self):
        out = self.run_news(["A"])
        hint = out.index("PRESS CAR RET TO STOP THE NEWS")
        self.assertLess(hint, out.index("HEADLINE A\n  SUMMARY OF STORY A."))
        self.assertIn("HEADLINE F\n  SUMMARY OF STORY F.", out)
        self.assertNotIn("HEADLINE G", out)
        self.assertNotIn("?", out.replace("\a", ""))  # no questions between stories
        self.assertIn("- 30 -\n\n- - -", out)
        self.assertTrue(out.rstrip().endswith("TEAR HERE - - - - - - - - - - - - - - - -"))

    def broadcast(self, key: bytes) -> str:
        """Run the news; the visitor presses key once two stories are out."""
        link = KeyboardLink(["A"])
        pressed = []

        def read_waiting():
            text = BaudotCodec().decode(bytes(link.sent))
            if "SUMMARY OF STORY B." in text and not pressed:
                pressed.append(True)
                return key
            return b""

        link.read_waiting = read_waiting
        tty = Teletype(link, partial(BaudotCodec))
        with mock.patch.object(news, "fetch_feed", return_value=list(STORIES)):
            NewsProgram(self.settings, self.config).run(tty)  # returns: no exception
        return BaudotCodec().decode(bytes(link.sent)).replace("\r", "")

    def test_car_ret_stops_the_broadcast(self):
        out = self.broadcast(BaudotCodec().encode("\r"))
        self.assertIn("--- NEWS STOPPED ---", out)
        self.assertNotIn("HEADLINE D", out)
        self.assertNotIn("- 30 -", out)

    def test_break_stops_the_broadcast(self):
        link = KeyboardLink(["A"])
        pressed = []

        def break_received():  # once, after two stories
            if not pressed and "SUMMARY OF STORY B." in BaudotCodec().decode(bytes(link.sent)):
                pressed.append(True)
                return True
            return False
        link.break_received = break_received
        tty = Teletype(link, partial(BaudotCodec), stop_on_break=True)
        with mock.patch("ttystation.terminal.BREAK_SETTLE", 0), \
                mock.patch.object(news, "fetch_feed", return_value=list(STORIES)):
            NewsProgram(self.settings, self.config).run(tty)  # returns: no exception
        out = BaudotCodec().decode(bytes(link.sent)).replace("\r", "")
        self.assertIn("PRESS BREAK TO STOP THE NEWS", out)
        self.assertIn("--- NEWS STOPPED ---", out)
        self.assertNotIn("HEADLINE D", out)

    def test_other_keys_do_not_stop_the_broadcast(self):
        out = self.broadcast(BaudotCodec().encode("Q")[-1:])
        self.assertNotIn("NEWS STOPPED", out)
        self.assertIn("- 30 -\n\n- - -", out)
        self.assertTrue(out.rstrip().endswith("TEAR HERE - - - - - - - - - - - - - - - -"))

    def test_other_stops_still_reach_the_station(self):
        link = KeyboardLink(["A"])
        tty = Teletype(link, partial(BaudotCodec))
        original = tty.check_stop
        calls = []

        def check():
            calls.append(1)
            if len(calls) == 30:
                tty.stop.request("operator pressed Ctrl+C")
            original()

        tty.check_stop = check
        with mock.patch.object(news, "fetch_feed", return_value=list(STORIES)), \
                self.assertRaises(PrintStopped):
            NewsProgram(self.settings, self.config).run(tty)

    def test_wire_down_prints_saved_news_with_its_time(self):
        received = datetime.now() - timedelta(hours=2)
        save_stories(cache_file(self.config["station"]["cache_dir"], "https://example.test/rss"),
                     "https://example.test/rss", STORIES[:2], received)
        out = self.run_news(["A"], fetched=FetchError("offline"))
        self.assertIn("THE WIRE IS DOWN. HERE IS THE LAST NEWS RECEIVED.", out)
        self.assertIn(f"TEST WIRE  {news.stamp(received)}", out)
        self.assertIn("SUMMARY OF STORY A.", out)

    def test_wire_down_and_nothing_recent(self):
        save_stories(cache_file(self.config["station"]["cache_dir"], "https://example.test/rss"),
                     "https://example.test/rss", STORIES, datetime.now() - timedelta(hours=30))
        out = self.run_news(["A"], fetched=FetchError("offline"))
        self.assertIn("THE WIRE IS DOWN. PLEASE TRY AGAIN LATER.", out)
        self.assertNotIn("HEADLINE", out)

    def test_successful_download_is_saved(self):
        self.run_news(["A"])
        path = cache_file(self.config["station"]["cache_dir"], "https://example.test/rss")
        stories, _ = load_stories(path, timedelta(hours=1), datetime.now())
        self.assertEqual(stories, STORIES)

    def test_stop_while_connecting_is_not_swallowed(self):
        with self.assertRaises(PrintStopped):
            self.run_news(["A"], fetched=PrintStopped("stop"))


class SavedCopyTests(unittest.TestCase):
    def test_damaged_file_is_ignored(self):
        path = Path(tempfile.mkdtemp()) / "news-x.json"
        path.write_text("{not json")
        self.assertIsNone(load_stories(path, timedelta(hours=1), datetime.now()))

    def test_file_names_are_safe(self):
        name = cache_file("c", "https://feeds.bbci.co.uk/news/world/rss.xml?a=../b").name
        self.assertEqual(name, "news-feeds-bbci-co-uk-news-world-rss-xml-a-b.json")


class Slow(BaseHTTPRequestHandler):
    def do_GET(self):
        time.sleep(3)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"late")

    def log_message(self, *args):
        pass


class FetchTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Slow)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def test_gives_up_on_time(self):
        start = time.monotonic()
        with self.assertRaises(FetchError):
            fetch(self.url, 0.5, "test")
        self.assertLess(time.monotonic() - start, 1.5)

    def test_hanging_lookup_is_bounded(self):
        def hang(*args, **kwargs):
            time.sleep(5)
        start = time.monotonic()
        with mock.patch("urllib.request.urlopen", hang), self.assertRaises(FetchError):
            fetch("http://example.test/", 0.5, "test")
        self.assertLess(time.monotonic() - start, 1.5)

    def test_stop_request_ends_the_wait(self):
        def check():
            raise PrintStopped("stop")
        with self.assertRaises(PrintStopped):
            fetch(self.url, 5, "test", check=check)


if __name__ == "__main__":
    unittest.main()
