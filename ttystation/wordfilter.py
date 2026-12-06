"""The word filter: keeps profanity off the paper.

Telegrams sent from the web page, and telexes, are checked before they print
when the station has the filter on ([telegram] filter). The check is done
twice: at the exchange, so a sender is told at once to reword, and at the
station before printing.

Before matching, the text is undone the ways people disguise words:

    figures and signs for letters   0 O, 1 ! | I (or L), 3 E, 4 @ A, 5 $ S, 7 + T, 8 B, 9 G
    stretched letters               FUUUCK
    letters spaced or dotted apart  F U C K, F.U.C.K, F-U-C-K
    a letter starred out            F*CK, SH#T
    PH for F                        PHUCK

Words are matched whole (a few unmistakable stems also match with any
ending: SHITTY, FUCKING), never inside other words, so CLASS, ASSIST and
SCUNTHORPE print as they should. No filter catches everything a determined
person can invent; HOLD in the telegram settings lets the operator read web
telegrams before they print.

The word list is deliberately short and plain. A station adds its own words
with [telegram] filter_words.
"""

from __future__ import annotations

import re

# Stems that are profane with any ending.
STEMS = ("FUCK", "MOTHERFUCK", "SHIT", "BULLSHIT", "CUNT", "BITCH", "WHORE", "SLUT", "WANK",
         "TWAT", "COCKSUCK", "DICKHEAD", "ASSHOLE", "ARSEHOLE", "NIGGER", "NIGGA", "FAGGOT",
         "PORN", "JIZZ", "DILDO")
# Whole words only.
WORDS = {"ASS", "ASSES", "ARSE", "BASTARD", "BASTARDS", "BOLLOCKS", "BOLLOCK", "CLIT", "CUM",
         "FAG", "FAGS", "PISS", "PISSED", "PISSER", "PISSING", "PUSSY", "PUSSIES", "TITS",
         "TITTIES", "RETARD", "RETARDS", "RETARDED", "KIKE", "KIKES", "SPIC", "SPICS", "CHINK",
         "CHINKS", "WETBACK", "WETBACKS", "TRANNY", "TRANNIES", "GOOK", "GOOKS", "PAKI", "PAKIS",
         "COON", "COONS", "DYKE", "DYKES", "SKANK", "SKANKS"}

SWAPS = {"0": "O", "1": "I", "!": "I", "|": "I", "3": "E", "4": "A", "@": "A", "5": "S",
         "$": "S", "7": "T", "+": "T", "8": "B", "9": "G", "(": "C", "<": "C"}
SEPARATORS = re.compile(r"[.\-_'\"~,:;/\\]+")
HIDDEN = "*#"   # a letter blanked out: F*CK, SH#T


def _collapse(word: str) -> str:
    """FUUUCK -> FUCK (every run of a letter becomes one)."""
    return re.sub(r"(.)\1+", r"\1", word)


def _stretched(word: str) -> bool:
    return re.search(r"(.)\1\1", word) is not None


def _unstarred(token: str) -> list[str]:
    """F*CK -> FACK, FECK, FICK, FOCK, FUCK; a star at either end is dropped."""
    token = token.strip(HIDDEN)
    stars = sum(token.count(c) for c in HIDDEN)
    if not stars:
        return [token]
    if stars > 2:
        return [re.sub(r"[*#]", "", token)]
    out = [token]
    for _ in range(stars):
        out = [re.sub(r"[*#]", v, t, count=1) for t in out for v in "AEIOU"]
    return out


def _readings(token: str) -> set[str]:
    """The letters a disguised word may stand for."""
    out = set()
    for one, unstarred in ((one, t) for one in ("I", "L") for t in _unstarred(token)):
        swapped = "".join(one if ch in "1|" else SWAPS.get(ch, ch) for ch in unstarred)
        letters = re.sub(r"[^A-Z]", "", swapped)
        if letters:
            out.add(letters)
            if "PH" in letters:
                out.add(letters.replace("PH", "F"))
    return out


class WordFilter:
    def __init__(self, extra: list[str] | tuple[str, ...] = ()):
        self.words = set(WORDS)
        for word in extra:
            word = re.sub(r"[^A-Z]", "", str(word).upper())
            if len(word) >= 2:
                self.words.add(word)
                self.words.add(word + "S")
        self.stems = STEMS
        self._collapsed_words = {_collapse(w) for w in self.words}
        self._collapsed_stems = tuple(_collapse(s) for s in self.stems)

    def _bad(self, word: str) -> str | None:
        if word in self.words:
            return word
        for stem in self.stems:
            if word.startswith(stem):
                return stem
        if _stretched(word):  # FUUUCK, ASSSS: compare with the runs taken out
            short = _collapse(word)
            if short in self._collapsed_words:
                return short
            for stem in self._collapsed_stems:
                if short.startswith(stem):
                    return stem
        return None

    def _candidates(self, text: str) -> list[str]:
        tokens = text.upper().split()
        found: list[str] = []
        letters_run: list[str] = []  # F U C K: single characters in a row
        for token in tokens + [""]:
            if len(token) == 1:
                letters_run.append(token)
                continue
            if len(letters_run) >= 3:
                found.append("".join(letters_run))
            letters_run = []
            if not token:
                continue
            if token.isdigit():
                continue  # a plain number: 4 PM, 1964
            found.append(SEPARATORS.sub("", token))      # F.U.C.K
            found.extend(p for p in SEPARATORS.split(token) if p)  # WELL-KNOWN: each part
        return found

    def check(self, *texts: str) -> str | None:
        """The first profane word found, as the filter read it, or None."""
        for text in texts:
            for token in self._candidates(text or ""):
                for reading in _readings(token):
                    bad = self._bad(reading)
                    if bad:
                        return bad
        return None


def from_settings(settings: dict | None) -> WordFilter | None:
    """The filter a station's [telegram] settings ask for, or None if off."""
    settings = settings or {}
    if not settings.get("filter", True):
        return None
    return WordFilter(settings.get("filter_words") or [])
