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
_AFTER_HEADING: Final = 25


def lines_worth_showing(
    page: Page, sentence: str, *, near: str = "", limit: int, always: Sequence[int] = ()
) -> list[int]:
    """Return the lines to show, in order, about limit characters of them; a short page is shown whole."""
    lines = page.lines
    if sum(map(_cost, lines)) <= limit:
        return list(range(len(lines)))
    worth = _worth(page, sentence, near)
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


def _worth(page: Page, sentence: str, near: str) -> list[float]:
    wanted = _words(f"{sentence} {near}") - _ASKING
    asks_a_value = _ASKS_A_VALUE.search(sentence) is not None
    said = [_words(line.text) & wanted for line in page.lines]
    common = Counter(word for words in said for word in words)
    first = next((at for at, x in enumerate(page.lines) if x.path.rpartition("/")[2] == "h1"), None)
    worth: list[float] = []
    for at, (line, words) in enumerate(zip(page.lines, said, strict=True)):
        score: float = sum(3 / (1 + sqrt(common[word])) for word in words)
        score += sum(0.6 / (1 + sqrt(common[word])) for word in _words(line.heading) & wanted)
        if asks_a_value and _VALUE.search(line.text) and any(map(str.isdigit, line.text)):
            score += 1.2
        if line.is_data and _TELLING_FIELD.search(line.path):
            score += 2
        if line.is_data and line.row < 0 and line.path.count(".") < _FACTS_DEEP:
            score += 1
        if first is not None and 0 <= at - first <= _AFTER_HEADING:
            score += 2 - (at - first) * 0.05
        worth.append(score * 0.6 if len(line.text) > 200 else score)
    return worth


def _words(text: str) -> set[str]:
    return set(_WORDS.findall(text.casefold()))
