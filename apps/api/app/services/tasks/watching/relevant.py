"""Which lines of a long page are worth showing the model: what was asked about, values, and their neighbours."""

from collections import Counter
from collections.abc import Sequence
from math import sqrt
import re
from typing import Final

from app.services.tasks.watching.page import Line, Page

_WORDS = re.compile(r"[^\W\d_]{2,}")
#: Words of asking, not of what is asked about.
_ASKING: Final = frozenset(
    [
        "tell",
        "me",
        "when",
        "the",
        "this",
        "that",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "an",
        "to",
        "of",
        "in",
        "on",
        "for",
        "and",
        "or",
        "if",
        "it",
        "its",
        "under",
        "below",
        "above",
        "over",
        "than",
        "less",
        "more",
        "drops",
        "falls",
        "goes",
        "gets",
        "my",
        "from",
        "with",
        "at",
        "by",
        "about",
        "new",
        "any",
        "now",
        "out",
        "up",
        "down",
        "let",
        "know",
        "there",
    ]
)
_ASKS_A_VALUE = re.compile(r"[$£€₹¥]|price|cost|cheap|under|below|\d", re.IGNORECASE)
_VALUE = re.compile(r"[$£€₹¥]|\bprice|cost|usd|inr|per month|/mo", re.IGNORECASE)
_TELLING_FIELD = re.compile(r"price|avail|status|state|name|version")
#: A fact of the whole answer, not of one entry of a list in it.
_FACTS_DEEP: Final = 2
_LINE_COST_MAX: Final = 180
_LINE_OVERHEAD: Final = 8
#: The lines right after a page's main heading are usually what it is about.
_AFTER_HEADING: Final = range(26)
_FIRST_AFTER_HEADING: Final = 2.0
_LESS_EACH_LINE: Final = 0.05
#: What a line is worth for each word asked about that it says or stands under; a rare one more.
_SAYS_IT: Final = 3.0
_UNDER_IT: Final = 0.6
_HAS_A_VALUE: Final = 1.2
_IS_TELLING: Final = 2.0
_IS_A_FACT: Final = 1.0
#: A whole text says a word by chance.
_TEXT_CHARS: Final = 200
_A_TEXT_IS_WORTH: Final = 0.6


def lines_worth_showing(
    page: Page, sentence: str, *near: str, limit: int, always: Sequence[int] = ()
) -> list[int]:
    """Return the lines to show, in order, about limit characters of them; a short page is shown whole."""
    lines = page.lines
    if sum(map(_cost, lines)) <= limit:
        return list(range(len(lines)))
    worth = worth_of_lines(page, sentence, *near)
    kept, size = {at for at in always if at < len(lines)}, 0
    for at in sorted(range(len(lines)), key=lambda each: -worth[each]):
        if worth[at] <= 0 and size > limit / 2:
            break
        for beside in (at, at - 1, at + 1):
            if 0 <= beside < len(lines) and beside not in kept:
                kept.add(beside)
                size += _cost(lines[beside])
        if size > limit:
            break
    return sorted(kept)


def _cost(line: Line) -> int:
    return min(len(line.text), _LINE_COST_MAX) + _LINE_OVERHEAD


def worth_of_lines(page: Page, sentence: str, *near: str) -> list[float]:
    """Return how likely each line is to say what was asked about; 0 for one that says nothing of it."""
    wanted = _words(" ".join([sentence, *near])) - _ASKING
    asks_a_value = _ASKS_A_VALUE.search(sentence) is not None
    common = Counter(word for line in page.lines for word in _words(line.text) & wanted)
    rare = {word: 1 / (1 + sqrt(common[word])) for word in wanted}
    first = next((at for at, line in enumerate(page.lines) if line.is_headline), None)
    worth: list[float] = []
    for at, line in enumerate(page.lines):
        score = _SAYS_IT * sum(rare[word] for word in _words(line.text) & wanted)
        score += _UNDER_IT * sum(rare[word] for word in _words(line.heading) & wanted)
        if asks_a_value and _VALUE.search(line.text) and any(map(str.isdigit, line.text)):
            score += _HAS_A_VALUE
        if line.is_data:
            score += _worth_of_field(line)
        if first is not None and at - first in _AFTER_HEADING:
            score += _FIRST_AFTER_HEADING - (at - first) * _LESS_EACH_LINE
        worth.append(score * _A_TEXT_IS_WORTH if len(line.text) > _TEXT_CHARS else score)
    return worth


def _worth_of_field(line: Line) -> float:
    is_of_the_whole = line.row == -1 and line.path.count(".") < _FACTS_DEEP
    return (
        _TELLING_FIELD.search(line.path) is not None
    ) * _IS_TELLING + is_of_the_whole * _IS_A_FACT


def _words(text: str) -> set[str]:
    return set(_WORDS.findall(text.casefold()))
