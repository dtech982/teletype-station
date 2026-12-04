import unittest
from functools import partial

from ttystation.baudot import CR, FIGS, LF, LTRS, BaudotCodec, code_for, printable_figures, pulses
from ttystation.programs.banner import BannerProgram, clean_name, render_banner
from ttystation.programs.baudotname import BaudotNameProgram, code_lines
from ttystation.programs.hangman import WORDS, Hangman, HangmanProgram
from ttystation.programs.news import parse_feed
from ttystation.programs.numberguess import NumberGuesser, NumberGuessProgram
from ttystation.programs.telegram import telegram_body
from ttystation.terminal import Teletype
from ttystation.text import sanitize


class FakeLink:
    echoes_input = False

    def __init__(self, incoming=b""):
        self.sent = bytearray()
        self.incoming = incoming

    def write(self, data):
        self.sent += data

    def read(self, timeout):
        data, self.incoming = self.incoming, b""
        return data

    def discard_input(self):
        pass

    def discard_output(self):
        pass

    def break_received(self):
        return False

    def close(self):
        pass


class KeyboardLink(FakeLink):
    """Delivers one typed line per read, as a visitor would."""

    def __init__(self, lines):
        super().__init__()
        self.lines = [BaudotCodec().encode(line + "\r") for line in lines]

    def read(self, timeout):
        return self.lines.pop(0) if self.lines else b""


class BaudotTests(unittest.TestCase):
    def test_round_trip(self):
        text = "THE QUICK BROWN FOX 1234567890 - ? : $ ! & # ' ( ) . , ; / \""
        tx, rx = BaudotCodec(), BaudotCodec()
        self.assertEqual(rx.decode(tx.encode(text)), text)

    def test_shifts_only_when_needed(self):
        codes = BaudotCodec().encode("AB12CD")
        self.assertEqual(codes[0], LTRS)
        self.assertEqual(codes.count(FIGS), 1)
        self.assertEqual(codes.count(LTRS), 2)

    def test_ryry_codes(self):
        self.assertEqual(BaudotCodec().encode("RY")[1:], bytes([0x0A, 0x15]))

    def test_unshift_on_space(self):
        tx = BaudotCodec(unshift_on_space=True)
        rx = BaudotCodec(unshift_on_space=True)
        self.assertEqual(rx.decode(tx.encode("12 34")), "12 34")

    def test_pulses_first_bit_left(self):
        self.assertEqual(pulses(code_for("D")[0]), "X..X.")
        self.assertEqual(pulses(LTRS), "XXXXX")
        self.assertEqual(code_for("D"), (0x09, LTRS))
        self.assertEqual(code_for("."), (0x1C, FIGS))
        self.assertEqual(code_for(" "), (0x04, None))

    def test_ita2_differs(self):
        self.assertIn("+", printable_figures("ita2"))
        self.assertNotIn("+", printable_figures("us"))


class TextTests(unittest.TestCase):
    charset = BaudotCodec().charset

    def test_sanitize(self):
        self.assertEqual(sanitize("Café “quoted” 50% — ok", self.charset),
                         'CAFE "QUOTED" 50 PERCENT - OK')

    def test_drops_unknown(self):
        self.assertEqual(sanitize("a*b^c", self.charset), "ABC")


class TeletypeTests(unittest.TestCase):
    def make(self, incoming=b"", width=10):
        link = FakeLink(incoming)
        return Teletype(link, BaudotCodec, width=width), link

    def test_hard_wrap_at_width(self):
        tty, link = self.make()
        tty.write("A" * 15)
        self.assertEqual(link.sent.count(CR), 1)
        self.assertEqual(tty.column, 5)

    def test_paragraph_wraps_words(self):
        tty, link = self.make(width=12)
        tty.paragraph("ONE TWO THREE FOUR FIVE")
        text = BaudotCodec().decode(bytes(link.sent)).replace("\r", "")
        self.assertEqual(text.splitlines(), ["ONE TWO", "THREE FOUR", "FIVE"])

    def test_read_line(self):
        typed = BaudotCodec().encode("HELLO 42\r")
        tty, link = self.make(incoming=typed)
        self.assertEqual(tty.read_line(), "HELLO 42")
        self.assertIn(LF, link.sent)  # line feed after the visitor's CAR RET
        self.assertEqual(tty.column, 0)


class ProgramTests(unittest.TestCase):
    def test_parse_rss(self):
        rss = b"""<?xml version="1.0"?><rss><channel><title>X</title>
        <item><title>Storm &amp; flood</title><description>&lt;p&gt;Heavy rain.&lt;/p&gt;</description></item>
        </channel></rss>"""
        stories = parse_feed(rss)
        self.assertEqual(len(stories), 1)
        self.assertEqual(stories[0].title, "Storm & flood")
        self.assertEqual(stories[0].summary, "Heavy rain.")

    def test_parse_atom(self):
        atom = b"""<feed xmlns="http://www.w3.org/2005/Atom"><title>X</title>
        <entry><title>Headline</title><summary>Text</summary></entry></feed>"""
        self.assertEqual(parse_feed(atom)[0].title, "Headline")

    def test_telegram_stop(self):
        self.assertEqual(telegram_body("ARRIVING TUESDAY. MEET ME."), "ARRIVING TUESDAY STOP MEET ME STOP")


class HangmanTests(unittest.TestCase):
    def test_win_by_letters(self):
        game = Hangman("PAPER")
        self.assertEqual(game.pattern(), "- - - - -")
        for letter in "PAER":
            game.guess(letter)
        self.assertTrue(game.solved)
        self.assertTrue(game.over)

    def test_misses_and_repeats(self):
        game = Hangman("PAPER", max_misses=2)
        self.assertEqual(game.guess("P"), "hit")
        self.assertEqual(game.guess("P"), "repeat")
        self.assertEqual(game.guess("7"), "invalid")
        self.assertEqual(game.guess("Z"), "miss")
        self.assertEqual(game.guess("Z"), "repeat")
        self.assertFalse(game.over)
        self.assertEqual(game.guess("Q"), "miss")
        self.assertTrue(game.over)
        self.assertFalse(game.solved)

    def test_whole_word(self):
        game = Hangman("PAPER")
        self.assertEqual(game.guess("PIPER"), "wrong_word")
        self.assertEqual(game.misses_left, 5)
        self.assertEqual(game.guess("PAPER"), "solved")
        self.assertEqual(game.pattern(), "P A P E R")

    def test_builtin_words_are_letters(self):
        self.assertTrue(all(w.isalpha() and w.isupper() for w in WORDS))


class NumberGuessTests(unittest.TestCase):
    def play(self, secret, low=1, high=100):
        game = NumberGuesser(low, high)
        while True:
            guess = game.next_guess()
            if guess == secret:
                return game.guesses
            game.higher() if secret > guess else game.lower()

    def test_finds_every_number_within_limit(self):
        limit = NumberGuesser.max_guesses(1, 100)
        self.assertEqual(limit, 7)
        for secret in range(1, 101):
            for _ in range(5):  # the middle is picked at random
                self.assertLessEqual(self.play(secret), limit)

    def test_catches_fibbing(self):
        game = NumberGuesser(1, 3)
        game.next_guess()
        game.higher()
        game.next_guess()
        game.higher()
        self.assertTrue(game.caught_fibbing)


class NameTests(unittest.TestCase):
    charset = BaudotCodec().charset

    def test_clean_name(self):
        self.assertEqual(clean_name("  José  o'brien!! 42 ", self.charset, 20), "JOSE O'BRIEN")
        self.assertEqual(clean_name("ABCDEFGHIJ KLMNOPQRSTUV", self.charset, 20), "ABCDEFGHIJ KLMNOPQRS")
        self.assertEqual(clean_name("1234", self.charset, 20), "")

    def test_banner_fits_and_uses_own_letters(self):
        for name in ["A", "DIMA", "JOHN SMITH", "ALEXANDER", "MARY-JANE O'BRIEN",
                     "WOLFESCHLEGELSTEINHA", "A B C D E F G H I J"]:
            lines = render_banner(name, 72)
            self.assertTrue(all(len(line) <= 72 for line in lines), name)
            self.assertLessEqual(len(lines), 23, name)
            self.assertTrue(set("".join(lines)) <= set(name) | {" "}, name)
            self.assertTrue(all(line == line.rstrip() for line in lines), name)

    def test_banner_double_width_when_it_fits(self):
        lines = render_banner("DIMA", 72)
        self.assertEqual(len(lines), 7)
        self.assertIn("DDDDDDDD", lines[0])

    def test_code_lines_show_shifts(self):
        self.assertEqual(code_lines("D."), [
            "  LTRS  XXXXX   SHIFT TO LETTERS",
            "  D     X..X.",
            "  FIGS  XX.XX   SHIFT TO FIGURES",
            "  .     ..XXX",
        ])


class GameProgramTests(unittest.TestCase):
    def run_program(self, program, typed):
        link = KeyboardLink(typed)
        tty = Teletype(link, BaudotCodec, width=72)
        program.run(tty)
        return BaudotCodec().decode(bytes(link.sent)).replace("\r", "")

    def test_hangman_session(self):
        settings = {"max_misses": 6, "words": ["PAPER"], "idle_timeout": 1}
        out = self.run_program(HangmanProgram(settings, {}), ["P", "Z", "PAPER", "N"])
        self.assertIn("- - - - -   MISSES: NONE (6 LEFT)   LETTER: ", out)
        self.assertIn("P A P E R   YOU GOT IT WITH 1 MISS.", out)

    def test_hangman_walkaway(self):
        settings = {"max_misses": 6, "words": ["PAPER"], "idle_timeout": 0.05}
        out = self.run_program(HangmanProgram(settings, {}), [])
        self.assertIn("NO ANSWER", out)

    def test_banner_session(self):
        settings = {"max_chars": 20, "feed_lines": 2, "idle_timeout": 1}
        config = {"station": {"name": "TEST STATION"}}
        out = self.run_program(BannerProgram(settings, config), ["DIMA"])
        self.assertIn("DDDDDDDD", out)
        self.assertIn("TEST STATION", out)

    def test_baudot_session(self):
        settings = {"max_chars": 20, "feed_lines": 2, "idle_timeout": 1}
        config = {"printer": {"code": "us"}}
        out = self.run_program(BaudotNameProgram(settings, config), ["DI"])
        self.assertIn("  D     X..X.", out)
        self.assertIn("SECONDS TO SEND", out)

    def test_blank_name_returns(self):
        settings = {"max_chars": 20, "feed_lines": 2, "idle_timeout": 1}
        out = self.run_program(BannerProgram(settings, {}), ["123"])
        self.assertIn("NO NAME GIVEN", out)

    def test_guess_session(self):
        settings = {"low": 1, "high": 1, "idle_timeout": 1}
        out = self.run_program(NumberGuessProgram(settings, {}), ["Y", "N"])
        self.assertIn("GUESS 1: IS IT 1? ", out)
        self.assertIn("FOUND IT IN 1 GUESS.", out)


if __name__ == "__main__":
    unittest.main()
