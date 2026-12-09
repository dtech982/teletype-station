import copy
import tempfile
import unittest
import unittest.mock
from functools import partial
from pathlib import Path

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
    """Delivers one typed line per read, as a visitor would. Bytes are
    delivered as they are (BREAK, WRU...)."""

    def __init__(self, lines, codec=BaudotCodec):
        super().__init__()
        self.lines = [line if isinstance(line, bytes) else codec().encode(line + "\r")
                      for line in lines]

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


class MenuTests(unittest.TestCase):
    def setUp(self):
        from ttystation.config import DEFAULTS
        self.config = copy.deepcopy(DEFAULTS)

    def build(self):
        from ttystation.programs import build_menu, load_programs
        programs = load_programs(self.config)
        return programs, build_menu(self.config, programs)

    def test_default_main_menu_is_short(self):
        _, menu = self.build()
        self.assertEqual([e.key for e in menu], ["A", "N", "T", "P", "G"])
        games = menu[-1]
        self.assertEqual(games.title, "GAMES")
        self.assertEqual([p.key for p in games.items], ["H", "G", "O", "S", "F", "U"])

    def test_one_program_left_in_a_category_shows_directly(self):
        self.config["station"]["programs"] = ["about", "news", "hangman"]
        _, menu = self.build()
        self.assertEqual([(e.key, e.title) for e in menu],
                         [("A", "ABOUT THIS MACHINE"), ("N", "LATEST NEWS"), ("H", "HANGMAN")])

    def test_unlisted_programs_go_last(self):
        self.config["station"]["menu"] = ["telegram"]
        programs, menu = self.build()
        self.assertEqual(menu[0].key, "T")
        self.assertEqual(len(menu), len(programs))

    def test_clashing_main_menu_keys_rejected(self):
        self.config["station"]["menu"] = [
            "hangman", {"key": "H", "title": "MORE", "programs": ["news", "weather"]}]
        with self.assertRaises(SystemExit):
            self.build()

    def test_unknown_program_in_menu_rejected(self):
        self.config["station"]["menu"] = ["nope"]
        with self.assertRaises(SystemExit):
            self.build()

    def run_station(self, typed, **tty_options):
        from ttystation.station import Station
        programs, menu = self.build()
        link = KeyboardLink(typed)
        tty = Teletype(link, partial(BaudotCodec), **tty_options)
        with self.assertRaises(EOFError):
            with unittest.mock.patch.object(Station, "run_program", lambda s, p: tty.line(f"RAN {p.title}")):
                original = tty.read_line

                def read_line(*args, **kwargs):
                    if not link.lines:
                        raise EOFError
                    return original(*args, **kwargs)
                tty.read_line = read_line
                Station(tty, self.config, programs, menu).run()
        return BaudotCodec().decode(bytes(link.sent))

    def test_submenu_runs_chosen_program(self):
        out = self.run_station(["G", "H"])
        self.assertIn("GAMES\r\n  H  HANGMAN", out)
        self.assertIn("RAN HANGMAN", out)

    def test_wrong_key_gets_short_hint_not_whole_menu(self):
        out = self.run_station(["X"])
        self.assertIn("NOT UNDERSTOOD. TYPE A, N, T, P OR G.", out)
        self.assertEqual(out.count("ABOUT THIS MACHINE"), 1)

    def test_blank_in_submenu_returns_to_main(self):
        out = self.run_station(["P", "", "A"])
        self.assertIn("PRINT YOUR PHOTO", out)
        self.assertEqual(out.count("  A  ABOUT THIS MACHINE"), 3)  # start, back, after About
        self.assertIn("RAN ABOUT THIS MACHINE", out)

    def test_break_at_main_menu_starts_over(self):
        with unittest.mock.patch("ttystation.terminal.BREAK_SETTLE", 0):
            out = self.run_station([b"\x00", "A"], stop_on_break=True)
        self.assertEqual(out.count("  A  ABOUT THIS MACHINE"), 3)  # start, after BREAK, after About
        self.assertIn("RAN ABOUT THIS MACHINE", out)

    def test_break_in_submenu_returns_to_main(self):
        with unittest.mock.patch("ttystation.terminal.BREAK_SETTLE", 0):
            out = self.run_station(["P", b"\x00", "A"], stop_on_break=True)
        self.assertEqual(out.count("  A  ABOUT THIS MACHINE"), 3)
        self.assertIn("RAN ABOUT THIS MACHINE", out)


class KeyTests(unittest.TestCase):
    """Each Teletype key keeps its original job."""

    def setUp(self):
        patcher = unittest.mock.patch("ttystation.terminal.BREAK_SETTLE", 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_line_feed_only_feeds_paper(self):
        tty = Teletype(KeyboardLink([BaudotCodec().encode("A\nB\r")]), partial(BaudotCodec))
        self.assertEqual(tty.read_line("NAME? "), "AB")

    def test_break_abandons_a_question(self):
        from ttystation.terminal import BREAK_STOP, PrintStopped
        tty = Teletype(KeyboardLink([b"\x00", "A"]), partial(BaudotCodec), stop_on_break=True)
        with self.assertRaises(PrintStopped) as stop:
            tty.read_line("NAME? ")
        self.assertEqual(stop.exception.reason, BREAK_STOP)

    def test_break_ignored_when_not_set_up(self):
        tty = Teletype(KeyboardLink([b"\x00", "A"]), partial(BaudotCodec))
        self.assertEqual(tty.read_line("NAME? "), "A")

    def test_wru_gets_the_answer_back(self):
        ita2 = partial(BaudotCodec, "ita2")
        link = KeyboardLink([ita2().encode("X") + ita2().encode("\x05"), "A"], codec=ita2)
        tty = Teletype(link, ita2, answerback="MUSEUM STATION 1")
        self.assertEqual(tty.read_line("NAME? "), "A")  # the X before WRU is dropped
        out = BaudotCodec("ita2").decode(bytes(link.sent))
        self.assertEqual(out, "NAME? \r\nMUSEUM STATION 1\r\nNAME? \r\n")

    def test_answer_back_fits_the_drum(self):
        tty = Teletype(FakeLink(), partial(BaudotCodec), answerback="the long-named teletype station")
        self.assertEqual(tty.answerback, "THE LONG-NAMED TELET")

    def test_us_figures_d_is_a_dollar_sign(self):
        us = BaudotCodec()
        tty = Teletype(KeyboardLink([us.encode("$5\r")]), partial(BaudotCodec))
        self.assertEqual(tty.read_line(), "$5")


class AboutTests(unittest.TestCase):
    def test_prints_introduction(self):
        from ttystation.programs.about import AboutProgram
        link = FakeLink()
        AboutProgram({}, {}).run(Teletype(link, partial(BaudotCodec)))
        out = BaudotCodec().decode(bytes(link.sent))
        self.assertIn("THIS IS A TELETYPE", out)
        self.assertTrue(all(len(row) <= 72 for row in out.split("\r\n")))

    def test_machine_line_and_own_text(self):
        from ttystation.programs.about import AboutProgram, machine_line
        self.assertEqual(machine_line("MODEL 15", 1943), "THIS MACHINE IS A TELETYPE MODEL 15, BUILT IN 1943.")
        self.assertEqual(machine_line("", 1943), "")
        link = FakeLink()
        AboutProgram({"paragraphs": ["hello there."], "model": "MODEL 28"}, {}).run(
            Teletype(link, partial(BaudotCodec)))
        out = BaudotCodec().decode(bytes(link.sent))
        self.assertIn("HELLO THERE.", out)
        self.assertIn("TELETYPE MODEL 28.", out)


class BellTests(unittest.TestCase):
    def make(self, bell=None, typed=()):
        link = KeyboardLink(list(typed))
        return link, Teletype(link, partial(BaudotCodec), bell=bell)

    @staticmethod
    def rings(link):
        return BaudotCodec().decode(bytes(link.sent)).count("\a")

    def test_events_ring_their_count(self):
        link, tty = self.make()
        self.assertTrue(tty.ring("win"))
        self.assertEqual(self.rings(link), 1)
        tty.ring("done")
        self.assertEqual(self.rings(link), 3)
        self.assertFalse(tty.ring("unknown"))

    def test_switched_off(self):
        link, tty = self.make({"enabled": False})
        for event in ("win", "received", "done", "attention"):
            self.assertFalse(tty.ring(event))
        tty.bell()  # the bell test still rings
        self.assertEqual(self.rings(link), 1)

    def test_zero_silences_one_event(self):
        link, tty = self.make({"done": 0})
        self.assertFalse(tty.ring("done"))
        self.assertTrue(tty.ring("win"))

    def test_short_printout_then_prompt_is_silent(self):
        link, tty = self.make(typed=["X"])
        tty.line("  A  ABOUT THIS MACHINE")
        tty.read_line("SELECTION: ")
        self.assertEqual(self.rings(link), 0)

    def test_long_printout_then_prompt_rings_once(self):
        link, tty = self.make({"long_seconds": 10}, typed=["Y", "Y"])
        tty.paragraph("WORD " * 20)  # about 16 seconds
        tty.read_line("MORE? ")
        tty.read_line("AGAIN? ")  # input reset the count: no second ring
        self.assertEqual(self.rings(link), 1)

    def test_bell_already_rung_counts(self):
        link, tty = self.make({"long_seconds": 10}, typed=["Y"])
        tty.paragraph("WORD " * 20)
        tty.ring("done")
        tty.read_line("SELECTION: ")
        self.assertEqual(self.rings(link), 2)  # only the two 'done' rings

    def test_keepsakes_ring_done(self):
        for program in (BannerProgram, BaudotNameProgram):
            link, tty = self.make(typed=["ADA"])
            program({"max_chars": 20, "feed_lines": 1, "idle_timeout": 5},
                     {"station": {"name": "T"}, "printer": {"code": "us"}}).run(tty)
            self.assertTrue(BaudotCodec().decode(bytes(link.sent)).rstrip("\r\n").endswith("\a\a"),
                            program.__name__)


class TelegramTests(unittest.TestCase):
    def run_telegram(self, typed, timeout=0.2):
        from ttystation.programs.telegram import TelegramProgram
        link = KeyboardLink(typed)
        tty = Teletype(link, partial(BaudotCodec))
        TelegramProgram({"idle_timeout": timeout}, {"station": {"name": "T"}}).run(tty)
        return BaudotCodec().decode(bytes(link.sent))

    def test_walking_away_cancels(self):
        out = self.run_telegram(["MOM"])  # no message typed
        self.assertIn("NO ANSWER. TELEGRAM CANCELLED.", out)
        self.assertNotIn("FROM:", out)

    def test_complete_telegram_prints(self):
        out = self.run_telegram(["MOM", "HOME SOON.", "ADA"], timeout=5)
        self.assertIn("HOME SOON STOP", out)

    def run_with(self, typed, settings=None, config=None, width=72):
        from ttystation.programs.telegram import TelegramProgram
        link = KeyboardLink(typed)
        tty = Teletype(link, partial(BaudotCodec), width=width)
        TelegramProgram({"idle_timeout": 5, **(settings or {})},
                        config or {"station": {"name": "T"}}).run(tty)
        return BaudotCodec().decode(bytes(link.sent)).replace("\r", "")

    def test_empty_message_cancels_before_from(self):
        out = self.run_with(["MOM", ""])
        self.assertIn("NO MESSAGE. TELEGRAM CANCELLED.", out)
        self.assertNotIn("FROM:", out)

    def test_too_long_message_is_asked_again(self):
        out = self.run_with(["MOM", "ONE TWO THREE FOUR", "HOME SOON", "ADA"], {"max_words": 3})
        self.assertIn("THAT IS 4 WORDS. UP TO 3", out)
        self.assertIn("HOME SOON ADA", out)
        self.assertNotIn("ONE TWO THREE FOUR", out.split("TYPE IT AGAIN")[-1])

    def test_classic_blank_reaches_both_edges(self):
        with tempfile.TemporaryDirectory() as d:
            config = {"station": {"name": "CAFE + BAR STATION", "cache_dir": d},
                      "weather": {"place": "SAN JOSE, CALIF."}}
            out = self.run_with(["MOM", "HOME SOON.", "ADA"], {"service": "NL"}, config, width=64)
        lines = out.splitlines()
        box = [l for l in lines if l[:1] in ".:'" and len(l) > 40]
        self.assertEqual(len(box), 9)
        self.assertTrue(all(len(l) == 64 for l in box), box)
        self.assertIn("T E L E G R A M", out)
        self.assertIn("SAN JOSE, CALIF.", out)
        self.assertIn("CBS001 CK 4 PD CAFE PLUS BAR", out)   # office letters, word count with signature
        self.assertIn("NL MOM", out)
        self.assertIn("HOME SOON STOP ADA", out)
        self.assertIn("(4).", out)
        self.assertIn("AT POINT OF\nORIGIN.", out)   # the note wraps on narrower paper

    def test_narrow_paper_gets_the_plain_telegram(self):
        out = self.run_with(["MOM", "HOME SOON.", "ADA"], width=40)
        self.assertNotIn("T E L E G R A M", out)
        self.assertIn("T TELEGRAM", out)
        self.assertIn("FROM  ADA", out)

    def test_plain_style(self):
        out = self.run_with(["MOM", "HOME SOON.", ""], {"style": "plain"})
        self.assertIn("TO  MOM", out)
        self.assertIn("FROM  A FRIEND", out)
        self.assertNotIn("CLASS OF SERVICE", out)


class TelegramFormTests(unittest.TestCase):
    def test_numbers_count_on_and_wrap(self):
        from ttystation.telegram_form import Numbers
        with tempfile.TemporaryDirectory() as d:
            numbers = Numbers(Path(d) / "n.txt")
            self.assertEqual(numbers.next("TELETYPE STATION"), "TS001")
            self.assertEqual(Numbers(Path(d) / "n.txt").next("TELETYPE STATION"), "TS002")
            (Path(d) / "n.txt").write_text("999")
            self.assertEqual(numbers.next("X"), "X001")

    def test_date_line(self):
        from datetime import datetime, timezone, timedelta
        from ttystation.telegram_form import date_line
        dt = datetime(1964, 7, 28, 6, 14, tzinfo=timezone(timedelta(hours=-4), "EDT"))
        self.assertEqual(date_line(dt, "SY016"), "614A EDT JUL 28 64 SY016")
        dt = datetime(2026, 12, 6, 12, 5, tzinfo=timezone(timedelta(hours=-8), "PST"))
        self.assertEqual(date_line(dt, ""), "1205P PST DEC 06 26")

    def test_heading_width_follows_the_paper(self):
        from ttystation.telegram_form import heading, MIN_CLASSIC_WIDTH
        for width in (MIN_CLASSIC_WIDTH, 72, 100):
            lines = heading(width, "A VERY LONG STATION NAME THAT DOES NOT FIT AT ALL", "")
            self.assertTrue(all(len(l) == width for l in lines))
        self.assertEqual(heading(MIN_CLASSIC_WIDTH - 1, "T", ""), [])


class EchoLink(FakeLink):
    """A single current loop: everything sent comes back as input."""

    def __init__(self):
        super().__init__()
        self.waiting = bytearray()

    def write(self, data):
        super().write(data)
        self.waiting += data

    def read_waiting(self):
        data, self.waiting = bytes(self.waiting), bytearray()
        return data

    def discard_input(self):
        self.waiting.clear()


class LaggingEchoLink(EchoLink):
    """The echo of each chunk arrives only after the next write, as it does
    through a USB adapter that is still sending."""

    def __init__(self):
        super().__init__()
        self.in_flight = b""

    def write(self, data):
        FakeLink.write(self, data)
        self.waiting += self.in_flight
        self.in_flight = data


class StopOnReturnTests(unittest.TestCase):
    TEXT = "THE QUICK BROWN FOX JUMPED OVER THE LAZY DOG'S BACK 1234567890. " * 3

    def test_own_echo_does_not_stop(self):
        link = EchoLink()
        tty = Teletype(link, partial(BaudotCodec))
        with tty.stop_on_return():
            tty.paragraph(self.TEXT)
        self.assertIn("1234567890", BaudotCodec().decode(bytes(link.sent)))

    def press(self, link, change):
        """Change what comes back once some text has printed: a keypress."""
        original = link.write

        def write(data):
            original(data)
            if len(link.sent) > 30 and not getattr(link, "pressed", False):
                link.pressed = True
                change(link.waiting)
        link.write = write

    def assert_stops(self, link):
        from ttystation.terminal import RETURN_STOP, PrintStopped
        tty = Teletype(link, partial(BaudotCodec))
        with self.assertRaises(PrintStopped) as stop:
            with tty.stop_on_return():
                tty.paragraph(self.TEXT)
        self.assertEqual(stop.exception.reason, RETURN_STOP)
        self.assertLess(len(link.sent), 60)

    def assert_keeps_printing(self, link):
        tty = Teletype(link, partial(BaudotCodec))
        with tty.stop_on_return():
            tty.paragraph(self.TEXT)
        self.assertIn("1234567890", BaudotCodec().decode(bytes(link.sent)))

    def test_car_ret_between_characters_stops(self):
        link = EchoLink()
        self.press(link, lambda waiting: waiting.append(0x08))
        self.assert_stops(link)

    def test_car_ret_garbled_mid_character_stops(self):
        link = EchoLink()

        def garble(waiting):
            waiting[-1] = 0x00  # CAR RET's one mark pulse lost against spaces
        self.press(link, garble)
        self.assert_stops(link)

    def test_other_keys_do_not_stop(self):
        link = EchoLink()
        self.press(link, lambda waiting: waiting.append(0x03))  # A typed between characters
        self.assert_keeps_printing(link)
        link = EchoLink()

        def garble(waiting):
            waiting[-2] = 0x1B if waiting[-2] != 0x1B else 0x1F  # another key garbles a character
        self.press(link, garble)
        self.assert_keeps_printing(link)

    def test_echoed_car_ret_after_garble_does_not_stop(self):
        link = EchoLink()
        tty = Teletype(link, partial(BaudotCodec), width=20)  # narrow: many CAR RETs
        original = link.write

        def write(data):
            original(data)
            cr = data.find(0x08)
            if len(link.sent) > 30 and cr >= 2 and not getattr(link, "garbled", False):
                link.garbled = True  # a keypress turns the code before CAR RET into CAR RET
                link.waiting[len(link.waiting) - len(data) + cr - 2] = 0x08
        link.write = write
        with tty.stop_on_return():
            tty.paragraph(self.TEXT)
        self.assertTrue(link.garbled)
        self.assertIn("1234567890", BaudotCodec().decode(bytes(link.sent)))

    def test_late_echo_of_earlier_output_does_not_stop(self):
        link = LaggingEchoLink()
        tty = Teletype(link, partial(BaudotCodec))
        tty.line("PRESS CAR RET TO STOP THE NEWS AND RETURN TO THE MENU.")
        with tty.stop_on_return():
            tty.paragraph(self.TEXT)
        self.assertIn("1234567890. THE", BaudotCodec().decode(bytes(link.sent)).replace("\r\n", " "))

    def test_keys_ignored_outside(self):
        link = EchoLink()
        link.waiting += b"\x03"  # typed before: discarded on entry
        tty = Teletype(link, partial(BaudotCodec))
        tty.line("MENU")  # not inside stop_on_return: never checks
        with tty.stop_on_return():
            tty.line("NEWS")
        self.assertIn("NEWS", BaudotCodec().decode(bytes(link.sent)))
