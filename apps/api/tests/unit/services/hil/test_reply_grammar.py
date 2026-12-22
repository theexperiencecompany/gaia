"""The plain-decisions grammar: which whole replies are decided in code, and which go to the AI."""

import pytest

from app.constants.hil import ApprovalDecision
from app.services.hil.reply_grammar import PlainDecisions, read_plain_decisions


@pytest.mark.parametrize(
    ("message", "every"),
    [
        ("yes", "approve"),
        ("No.", "deny"),
        ("yes to both", "approve"),
        ("no to all", "deny"),
        ("create", "approve"),
        ("Go ahead!", "approve"),
        ("do it", "approve"),
        ("yes create it", "approve"),
        ("yes do it", "approve"),
    ],
)
def test_a_reply_of_one_plain_word_decides_every_item(
    message: str, every: ApprovalDecision
) -> None:
    assert read_plain_decisions(message) == PlainDecisions(every=every)


@pytest.mark.parametrize(
    ("message", "numbered"),
    [
        ("1 yes 2 no", ((1, "approve"), (2, "deny"))),
        ("1 yes, 2 no", ((1, "approve"), (2, "deny"))),
        ("yes 1 and 3", ((1, "approve"), (3, "approve"))),
        ("yes 1 no 2", ((1, "approve"), (2, "deny"))),
        ("yes #2", ((2, "approve"),)),
        ("1 and 3 yes, 2 no", ((1, "approve"), (2, "deny"), (3, "approve"))),
    ],
)
def test_a_numbered_reply_decides_each_number_it_names(
    message: str, numbered: tuple[tuple[int, ApprovalDecision], ...]
) -> None:
    assert read_plain_decisions(message) == PlainDecisions(numbered=numbered)


@pytest.mark.parametrize(
    "message",
    [
        "yes but cc finance",
        "hmm",
        "1 yes 1 no",
        "yes no",
        "1 2",
        "yes 1 2 no",
        "both",
        "yes to all 2",
        "1 all",
        "2 both yes",
        "make it 9am",
        "",
    ],
)
def test_anything_but_plain_decisions_is_left_to_the_ai(message: str) -> None:
    assert read_plain_decisions(message) is None
