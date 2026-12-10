"""Programs added by an update reach stations whose config.toml lists its own menu."""

import tempfile
import tomllib
import unittest
from pathlib import Path

from ttystation.config import load_config
from ttystation.programs import Category, build_menu, load_programs

OLD = '''[station]
name = "TEST STATION"
# Programs that are switched on. Remove a name to hide it.
programs = ["about", "news", "weather", "telegram", "photo", "hangman", "guess", "banner", "baudot"]
# Main menu, in order.
menu = [
  "about",
  { key = "N", title = "NEWS AND WEATHER", programs = ["news", "weather"] },
  "telegram",
  { key = "P", title = "PRINT SOMETHING TO TAKE HOME", programs = ["photo", "banner", "baudot"] },
  { key = "G", title = "GAMES", programs = ["hangman", "guess"] },
]
submenu_timeout = 120   # seconds a submenu waits

[telex]
enabled = false
'''


WOLFPACK = "WOLFPACK: ESCORT THE CONVOY"


class NewProgramTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.folder / "config.toml"

    def games(self, text=None):
        if text is not None:
            self.path.write_text(text)
        config, _ = load_config(str(self.path))
        menu = build_menu(config, load_programs(config, {}))
        return [p.title for e in menu if isinstance(e, Category) and e.key == "G" for p in e.items]

    def test_added_once_to_the_list_and_games(self):
        self.assertEqual(self.games(OLD), ["HANGMAN", "THE MACHINE GUESSES YOUR NUMBER",
                                           "TICK-TACK-TOE", "THE 1929 STOCK MARKET",
                                           "MAKE THE FRONT PAGE", WOLFPACK])
        text = self.path.read_text()
        self.assertIn('{ key = "G", title = "GAMES", programs = ["hangman", "guess", "tictactoe", '
                      '"ticker", "headline", "wolfpack"] },', text)
        self.assertIn('"banner", "baudot", "tictactoe", "ticker", "headline", "wolfpack"]', text)
        self.assertIn("# Programs that are switched on. Remove a name to hide it.", text)  # kept
        self.assertIn("submenu_timeout = 120   # seconds a submenu waits", text)
        station = tomllib.loads(text)["station"]
        self.assertEqual(station["programs_added"], ["tictactoe", "ticker", "headline", "wolfpack",
                                                     "telex"])
        self.assertEqual(self.games(), ["HANGMAN", "THE MACHINE GUESSES YOUR NUMBER",
                                        "TICK-TACK-TOE", "THE 1929 STOCK MARKET",
                                        "MAKE THE FRONT PAGE", WOLFPACK])
        self.assertEqual(self.path.read_text(), text)  # nothing more to do

    def test_one_removed_afterwards_stays_removed(self):
        self.games(OLD)
        text = "\n".join(line.replace(', "headline"', "") if "programs_added" not in line else line
                         for line in self.path.read_text().split("\n"))
        self.assertEqual(self.games(text), ["HANGMAN", "THE MACHINE GUESSES YOUR NUMBER",
                                            "TICK-TACK-TOE", "THE 1929 STOCK MARKET", WOLFPACK])

    def test_a_station_updated_before_gets_only_the_newest(self):
        text = (OLD.replace('"guess", "banner", "baudot"]', '"guess", "banner", "baudot", "tictactoe", "headline"]')
                .replace('["hangman", "guess"]', '["hangman", "guess", "tictactoe", "headline"]')
                .replace("submenu_timeout = 120", 'programs_added = ["tictactoe", "headline"]\nsubmenu_timeout = 120'))
        self.assertEqual(self.games(text), ["HANGMAN", "THE MACHINE GUESSES YOUR NUMBER", "TICK-TACK-TOE",
                                            "MAKE THE FRONT PAGE", "THE 1929 STOCK MARKET", WOLFPACK])
        self.assertEqual(tomllib.loads(self.path.read_text())["station"]["programs_added"],
                         ["tictactoe", "headline", "ticker", "wolfpack", "telex"])

    def test_a_station_that_chose_already_is_left_alone(self):
        text = OLD.replace('"guess", "banner"', '"guess", "headline", "banner"')
        self.assertEqual(self.games(text), ["HANGMAN", "THE MACHINE GUESSES YOUR NUMBER",
                                            "TICK-TACK-TOE", "THE 1929 STOCK MARKET", WOLFPACK])

    def main_menu(self, text=None):
        if text is not None:
            self.path.write_text(text)
        config, _ = load_config(str(self.path))
        menu = build_menu(config, load_programs(config, {}))
        return {e.key: [p.title for p in e.items] if isinstance(e, Category) else e.title
                for e in menu}

    def test_telegram_and_telex_become_send_a_message(self):
        text = (OLD.replace('  "telegram",\n', '  "telegram",   # the classic one\n  "telex",\n')
                .replace("enabled = false", 'enabled = true\nnumber = ""'))
        menu = self.main_menu(text)
        self.assertEqual(menu["M"], ["SEND A TELEGRAM", "SEND A TELEX"])
        self.assertNotIn("T", menu)
        self.assertNotIn("X", menu)
        written = self.path.read_text()
        self.assertIn('  { key = "M", title = "SEND A MESSAGE", programs = ["telegram", "telex"] },\n'
                      '  { key = "P"', written)                         # in the telegram's place
        self.assertIn('  { key = "N", title = "NEWS AND WEATHER"', written)   # the layout kept
        self.assertIn("telex", tomllib.loads(written)["station"]["programs_added"])
        moved = written.replace('  { key = "M", title = "SEND A MESSAGE", programs = ["telegram", '
                                '"telex"] },\n', '  "telegram",\n  "telex",\n')
        self.assertEqual(self.main_menu(moved)["X"], "SEND A TELEX")      # put back: it stays so
        self.assertEqual(self.main_menu()["T"], "SEND A TELEGRAM")

    def test_a_one_line_menu(self):
        text = OLD.replace(OLD[OLD.index("menu = ["):OLD.index("submenu_timeout")],
                           'menu = ["about", "telegram", "telex"]\n').replace("enabled = false",
                                                                              "enabled = true")
        self.assertEqual(self.main_menu(text)["M"], ["SEND A TELEGRAM", "SEND A TELEX"])
        self.assertEqual(tomllib.loads(self.path.read_text())["station"]["menu"],
                         ["about", {"key": "M", "title": "SEND A MESSAGE",
                                    "programs": ["telegram", "telex"]}])

    def test_m_taken_leaves_the_menu_alone(self):
        text = OLD.replace('{ key = "P", title', '{ key = "M", title')
        self.main_menu(text)
        self.assertNotIn("SEND A MESSAGE", self.path.read_text())

    def test_defaults_need_nothing(self):
        self.path.write_text('[station]\nname = "X"\n')
        self.assertIn("MAKE THE FRONT PAGE", self.games())
        self.assertEqual(self.path.read_text(), '[station]\nname = "X"\n')
