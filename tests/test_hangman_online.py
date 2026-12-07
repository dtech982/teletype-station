"""Hangman words from the internet, with saved and built-in words to fall back on."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ttystation import net
from ttystation.baudot import BaudotCodec
from ttystation.programs import hangman
from ttystation.programs.hangman import (WORDS, HangmanProgram, theme_query, words_from_reply)
from ttystation.terminal import Teletype

from .test_core import KeyboardLink


def item(word, *tags, freq="12.5"):
    return {"word": word, "score": 1000, "tags": [*tags, f"f:{freq}"]}


REPLY = json.dumps([
    item("lagoon", "n"), item("plankton", "n"), item("estuary", "n"), item("coral", "n"),
    item("seashore", "n"), item("harbor", "n"), item("pebble", "n"), item("seagull", "n"),
    item("whales", "n"),                       # a plural
    item("swimming", "n"),                     # -ING
    item("atlantic", "n", "prop"),             # a proper noun
    item("tidal", "adj"),                      # not a noun
    item("sea", "n"),                          # too short
    item("thalassocracy", "n"),                # too long
    item("brine", "n", freq="0.2"),            # too rare
    item("water", "n", freq="900"),            # too common to be any fun
    item("corpse", "n"),                       # no fun at a public machine
    item("ocean", "n"),                        # the theme itself
    item("tête", "n"),
]).encode()


TRAIN_WORDS = ["ENGINE", "CABOOSE", "TENDER", "WHISTLE", "DEPOT", "SIGNAL", "TRESTLE", "BOXCAR"]


class ReplyTests(unittest.TestCase):
    def test_only_good_words_are_kept(self):
        self.assertEqual(words_from_reply(REPLY, "THE OCEAN"),
                         ["LAGOON", "PLANKTON", "ESTUARY", "CORAL", "SEASHORE", "HARBOR",
                          "PEBBLE", "SEAGULL"])

    def test_a_bad_reply_gives_nothing(self):
        self.assertEqual(words_from_reply(b"<html>", "THE OCEAN"), [])
        self.assertEqual(words_from_reply(b'{"error": 1}', "THE OCEAN"), [])

    def test_theme_query(self):
        self.assertEqual(theme_query("THE POST OFFICE"), "post office")
        self.assertEqual(theme_query("RAILROADS"), "railroad")
        self.assertEqual(theme_query("THE GLASS"), "glass")


class PickTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        hangman._offline_until = 0.0
        self.addCleanup(setattr, hangman, "_offline_until", 0.0)
        hangman._recent.clear()
        self.addCleanup(hangman._recent.clear)

    def program(self, **settings):
        config = {"station": {"name": "TEST", "cache_dir": self.dir.name},
                  "news": {"user_agent": "ttystation-test"}, "telegram": {"filter": True}}
        base = {"max_misses": 6, "words": [], "idle_timeout": 1, "online": True,
                "online_timeout": 3, "themes": ["THE OCEAN"]}
        return HangmanProgram({**base, **settings}, config)

    def tty(self, typed=()):
        return Teletype(KeyboardLink(list(typed)), BaudotCodec, width=72)

    def test_online_word_on_a_theme_is_saved(self):
        with mock.patch.object(net, "fetch", return_value=REPLY) as fetch:
            word, theme = self.program().pick(self.tty())
        self.assertIn("ml=ocean", fetch.call_args[0][0])
        self.assertEqual(fetch.call_args[0][2], "ttystation-test")
        self.assertEqual(theme, "THE OCEAN")
        self.assertIn(word, words_from_reply(REPLY, "THE OCEAN"))
        saved = json.loads((Path(self.dir.name) / "hangman-words.json").read_text())
        self.assertEqual(saved["THE OCEAN"][0], "LAGOON")

    def test_offline_uses_saved_words_then_rests(self):
        (Path(self.dir.name) / "hangman-words.json").write_text(
            json.dumps({"TRAINS": TRAIN_WORDS, "THIN": ["ONE", "TWO"]}))
        down = mock.patch.object(net, "fetch", side_effect=net.FetchError("down"))
        with down as fetch:
            word, theme = self.program().pick(self.tty())
            self.assertEqual(theme, "TRAINS")
            self.assertIn(word, TRAIN_WORDS)
            self.program().pick(self.tty())
        self.assertEqual(fetch.call_count, 1)   # no second try while resting

    def test_offline_with_nothing_saved_uses_the_built_in_words(self):
        with mock.patch.object(net, "fetch", side_effect=net.FetchError("down")):
            word, theme = self.program().pick(self.tty())
        self.assertEqual(theme, "")
        self.assertIn(word, WORDS)

    def test_too_few_words_is_no_theme(self):
        thin = json.dumps([item("lagoon", "n"), item("coral", "n")]).encode()
        with mock.patch.object(net, "fetch", return_value=thin):
            word, theme = self.program().pick(self.tty())
        self.assertEqual(theme, "")
        self.assertIn(word, WORDS)

    def test_own_words_or_offline_never_go_online(self):
        with mock.patch.object(net, "fetch") as fetch:
            self.assertEqual(self.program(words=["PLATEN"]).pick(self.tty()), ("PLATEN", ""))
            word, theme = self.program(online=False).pick(self.tty())
        fetch.assert_not_called()
        self.assertEqual(theme, "")
        self.assertIn(word, WORDS)

    def play(self, typed, **settings):
        with mock.patch.object(net, "fetch", return_value=REPLY):
            link = KeyboardLink(list(typed))
            self.program(**settings).run(Teletype(link, BaudotCodec, width=72))
        return BaudotCodec().decode(bytes(link.sent)).replace("\r", "")

    def test_the_theme_is_secret_until_the_game_is_lost(self):
        out = self.play(["", "N"])
        self.assertIn("? GIVES A HINT FOR A MISS.", out)
        before, after = out.split("GIVING UP. THE WORD WAS")
        self.assertNotIn("THE OCEAN", before)
        self.assertIn("IT WAS A WORD ABOUT THE OCEAN.", after)

    def test_a_hint_costs_a_miss(self):
        out = self.play(["?", "?", "", "N"])
        self.assertIn("A WORD ABOUT THE OCEAN. THAT COSTS A MISS.", out)
        self.assertIn("MISSES: NONE (5 LEFT)", out)
        self.assertEqual(out.count("COSTS A MISS"), 1)        # asked again: free
        self.assertNotIn("IT WAS A WORD ABOUT", out)          # already told

    def test_show_theme_tells_it_at_the_start(self):
        out = self.play(["", "N"], show_theme=True)
        self.assertNotIn("? GIVES A HINT", out)
        self.assertIn("A WORD ABOUT THE OCEAN.\n", out.split("GIVING UP")[0])
        self.assertNotIn("IT WAS A WORD ABOUT", out)

    def test_no_hint_with_the_stations_own_words(self):
        out = self.play(["?", "", "N"], words=["PLATEN"])
        self.assertNotIn("? GIVES A HINT", out)
        self.assertIn("NO HINT FOR THIS ONE.", out)

    def test_no_word_twice_until_all_are_used(self):
        program = self.program(words=["ONE", "TWO", "THREE"])
        picks = [program.pick(self.tty())[0] for _ in range(3)]
        self.assertEqual(sorted(picks), ["ONE", "THREE", "TWO"])
        with mock.patch.object(net, "fetch", return_value=REPLY):
            online = [self.program().pick(self.tty())[0] for _ in range(8)]
        self.assertEqual(len(set(online)), 8)
        with mock.patch.object(net, "fetch", return_value=REPLY):
            word, theme = self.program().pick(self.tty())   # all 8 used: one comes round again
        self.assertEqual(theme, "THE OCEAN")
