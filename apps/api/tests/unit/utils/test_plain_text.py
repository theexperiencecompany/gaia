"""Markdown read as plain words: what a lock screen shows of a message GAIA wrote for a chat."""

import pytest

from app.utils.plain_text import cut_at_word, plain_text, spoken_text


@pytest.mark.parametrize(
    ("markdown", "words"),
    [
        ("It **dropped** to `$412`, the _lowest_ yet.", "It dropped to $412, the lowest yet."),
        ("See [the brief](https://heygaia.link/b/1) now", "See the brief now"),
        ("## Today\n\n- Pay rent\n- Call Priya", "Today\nPay rent\nCall Priya"),
        ("one\ntwo", "one two"),
        ("Run this:\n\n```sh\nmise dev\n```", "Run this:\nmise dev"),
        ("before\n\n---\n\nafter", "before\nafter"),
        ("<b>Pay</b> the <i>rent</i>", "Pay the rent"),
        ("one<br>two<BR/>three", "one two three"),
        ("<div>\n<p>Pay rent</p><p>today</p>\n</div>", "Pay rent today"),
        ("Type `<b>` here", "Type <b> here"),
        ("", ""),
    ],
)
def test_formatting_goes_and_the_words_stay(markdown: str, words: str) -> None:
    assert plain_text(markdown) == words


@pytest.mark.parametrize(
    ("text", "limit", "cut"),
    [
        ("Price dropped", 13, "Price dropped"),
        ("Price dropped again", 14, "Price dropped…"),
        ("Price dropped again", 13, "Price…"),
        ("Price dropped again", 8, "Price…"),
        ("Price dropped again today", 22, "Price dropped again…"),
        ("Price  dropped", 7, "Price…"),
        ("Supercalifragilistic", 6, "Super…"),
    ],
)
def test_a_long_text_ends_at_a_whole_word(text: str, limit: int, cut: str) -> None:
    assert cut_at_word(text, limit) == cut


def test_each_bubble_of_a_message_starts_its_own_line() -> None:
    message = "Paid the **rent**.<NEW_MESSAGE_BREAK>Anything else?"

    assert spoken_text(message) == "Paid the rent.\nAnything else?"
