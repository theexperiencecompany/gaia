"""A reply that leads with an open question's number answers that question with the rest of it."""

import pytest

from app.services.hil.reply_grammar import NumberedAnswer, read_numbered_answer

OPEN = {1, 2}


@pytest.mark.parametrize(
    ("message", "read"),
    [
        ("2 the work one", NumberedAnswer(2, "the work one")),
        ("2: the work one", NumberedAnswer(2, "the work one")),
        ("#1. yes", NumberedAnswer(1, "yes")),
        (
            "  1) use Tasks\nand archive the rest  ",
            NumberedAnswer(1, "use Tasks\nand archive the rest"),
        ),
        ("2 - no", NumberedAnswer(2, "no")),
    ],
)
def test_a_leading_open_number_picks_the_question(message: str, read: NumberedAnswer) -> None:
    assert read_numbered_answer(message, OPEN) == read


@pytest.mark.parametrize(
    "message",
    ["3 pm works", "2", "the work one", "2pm is fine", "yes 2", "12 of them"],
    ids=["not-open", "number-alone", "no-number", "no-space", "number-trails", "longer-number"],
)
def test_anything_else_is_no_numbered_answer(message: str) -> None:
    assert read_numbered_answer(message, OPEN) is None
