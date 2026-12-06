"""MAKE THE FRONT PAGE: headline mad libs."""

import copy
import random
import unittest
from datetime import datetime
from functools import partial

from ttystation.baudot import BaudotCodec
from ttystation.config import DEFAULTS
from ttystation.programs.headline import (BLANKS, BRIEFS, QUESTIONS, STORIES, HeadlineProgram,
                                          checked_stories, fill, front_page, pick_briefs,
                                          with_article)
from ttystation.terminal import Teletype

from .test_core import KeyboardLink

WORDS = {"NAME": "ADA", "PLACE": "PARIS", "ANIMAL": "GIRAFFE", "THING": "ACCORDION",
         "ACTION": "JUGGLED", "A_THING": "AN ACCORDION", "A_ANIMAL": "A GIRAFFE", "NUMBER": "99",
         "STATION": "TELETYPE STATION"}


class FrontPageTests(unittest.TestCase):
    def test_every_story_fills_and_fits(self):
        import re
        for story in STORIES:
            for part in story.values():
                self.assertLessEqual(set(re.findall(r"\{([A-Z_]+)\}", part)), BLANKS, part)
            for width in (40, 72, 100):
                lines = front_page(story, WORDS, width, "THE TELETYPE STATION GAZETTE",
                                   "SAN JOSE, CALIF.", datetime(2026, 12, 6))
                self.assertLessEqual(max(len(line) for line in lines), width, story["headline"])
                text = "\n".join(lines)
                self.assertNotIn("{", text)
                self.assertTrue(set(text) <= set(BaudotCodec().charset) | {"\n"}, story["headline"])

    def test_briefs_fill_and_fit(self):
        import re
        for brief in BRIEFS:
            self.assertLessEqual(set(re.findall(r"\{([A-Z_]+)\}", brief)), BLANKS, brief)
        for width in (40, 72):
            lines = front_page(STORIES[0], WORDS, width, "GAZETTE", briefs=BRIEFS)
            self.assertLessEqual(max(len(line) for line in lines), width)
            text = "\n".join(lines)
            self.assertNotIn("{", text)
            self.assertTrue(set(text) <= set(BaudotCodec().charset) | {"\n"})
        lines = front_page(STORIES[0], WORDS, 72, "GAZETTE", briefs=["{THING} PRICES DOUBLE IN {PLACE}"])
        self.assertEqual(lines[-3:], ["IN OTHER NEWS", "  ACCORDION PRICES DOUBLE IN PARIS", "-" * 72])
        self.assertNotIn("IN OTHER NEWS", front_page(STORIES[0], WORDS, 72, "GAZETTE"))

    def test_pick_briefs(self):
        self.assertEqual(len(set(pick_briefs(3))), 3)
        self.assertEqual(pick_briefs(0), [])
        self.assertEqual(pick_briefs(3, ["{name} rides again"], only_mine=True), ["{NAME} RIDES AGAIN"])

    def test_layout(self):
        lines = front_page(STORIES[0], WORDS, 72, "THE TELETYPE STATION GAZETTE", "SAN JOSE, CALIF.",
                           datetime(2026, 12, 6))
        text = "\n".join(lines)
        self.assertIn("VOL. 1  NO. 340", text)
        self.assertIn("SAN JOSE, CALIF., SUN. DEC. 6, 2026", text)
        self.assertIn("G I R A F F E   E L E C T E D   M A Y O R   O F   P A R I S", text)
        self.assertIn("PARIS, DEC. 6 (TELETYPE) -- IN THE UPSET OF THE CENTURY, A GIRAFFE", text)

    def test_articles_and_blanks(self):
        self.assertEqual((with_article("APPLE"), with_article("TEAPOT")), ("AN APPLE", "A TEAPOT"))
        self.assertEqual(fill("{NAME} AND {WHO}", {"NAME": "ADA"}), "ADA AND")

    def test_own_stories(self):
        mine = checked_stories([{"headline": "{animal} wins", "story": "it did."}, {"deck": "x"}, 3])
        self.assertEqual(mine, [{"headline": "{ANIMAL} WINS", "deck": "", "story": "IT DID."}])


class ProgramTests(unittest.TestCase):
    def run_program(self, typed, **settings):
        config = copy.deepcopy(DEFAULTS)
        config["headline"].update(idle_timeout=1, **settings)
        link = KeyboardLink(typed)
        random.seed(1)
        HeadlineProgram(config["headline"], config, {}).run(Teletype(link, partial(BaudotCodec)))
        return BaudotCodec().decode(bytes(link.sent)).replace("\r", "")

    def test_prints_a_front_page_between_tear_lines(self):
        out = self.run_program(["ADA", "PARIS", "GIRAFFE", "ACCORDION", "JUGGLED"])
        self.assertIn("THE TELETYPE STATION GAZETTE", out)
        self.assertEqual(out.count("TEAR HERE"), 2)
        self.assertIn("E X T R A", out)
        self.assertIn("PARIS, ", out)
        news = out.split("IN OTHER NEWS\n")[1].split("\n-----")[0]
        self.assertEqual(len([l for l in news.split("\n") if l.startswith("  ") and not l.startswith("    ")]), 3)

    def test_no_briefs(self):
        out = self.run_program(["ADA", "PARIS", "GIRAFFE", "ACCORDION", "JUGGLED"], briefs=0)
        self.assertNotIn("IN OTHER NEWS", out)

    def test_editor_picks_for_blank_answers(self):
        out = self.run_program(["", "", "", "", ""])
        self.assertEqual(out.count("THE EDITOR PICKS:"), len(QUESTIONS))
        self.assertIn("GAZETTE", out)

    def test_filter_asks_again(self):
        out = self.run_program(["ADA", "PARIS", "SH1T", "GIRAFFE", "ACCORDION", "JUGGLED"])
        self.assertIn("LET'S KEEP IT FIT TO PRINT", out)
        self.assertNotIn("SH1T", out.split("PRINTING.")[1])

    def test_walked_away(self):
        out = self.run_program(["ADA"])
        self.assertIn("GAME OVER", out)
        self.assertNotIn("GAZETTE", out)

    def test_only_mine_and_paper_name(self):
        out = self.run_program(["ADA", "PARIS", "GIRAFFE", "ACCORDION", "JUGGLED"], only_mine=True,
                               paper="The Daily Wire",
                               stories=[{"headline": "{NAME} OWNS {A_THING}", "story": "TRUE."}])
        self.assertIn("THE DAILY WIRE", out)
        self.assertIn("A D A   O W N S   A N   A C C O R D I O N", out)
