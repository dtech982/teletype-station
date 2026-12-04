"""Small helpers shared by the game programs."""

from __future__ import annotations

from ..terminal import Teletype

IDLE_MESSAGE = "NO ANSWER. GAME OVER, RETURNING TO MENU."


def play_again(tty: Teletype, timeout: float | None) -> bool:
    """Ask Y or N. Anything but Y, or no answer at all, means no."""
    answer = tty.read_line("PLAY AGAIN? Y OR N: ", timeout=timeout)
    return bool(answer) and answer[0] == "Y"


def plural(count: int, word: str) -> str:
    """'1 MISS', '2 MISSES', '1 GUESS', '0 GUESSES'."""
    if count == 1:
        return f"{count} {word}"
    return f"{count} {word}ES" if word.endswith(("S", "SH", "CH", "X")) else f"{count} {word}S"
