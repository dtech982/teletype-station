import unittest
from functools import partial

from ttystation.baudot import CR, FIGS, LF, LTRS, BaudotCodec, printable_figures
from ttystation.programs.news import parse_feed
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

    def close(self):
        pass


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


if __name__ == "__main__":
    unittest.main()
