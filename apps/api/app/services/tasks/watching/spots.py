"""Knowing a line again: the one most like the line that was proven, and whether it surely is it.

A line is its place and its company: the heading over it, what stands beside, before and after it,
the tags down to it. A site that moves things about leaves most of that; another product, another
number or another currency in the same place does not.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import cached_property, lru_cache
import re
from typing import Final

from app.models.watch_models import WatchSpot
from app.services.tasks.watching.numbers import numbers_in, shape
from app.services.tasks.watching.page import Line, Page, is_field

#: How alike a line must be to be taken for the proven one without asking.
SURE: Final = 0.85
#: What a line's own words weigh; the rest is where it stands.
_OWN_WORDS: Final = 0.15
#: How alike it must be to be worth naming to the model as the likeliest.
LIKELY: Final = 0.4
#: Lines this close in likeness cannot be told apart.
_MARGIN: Final = 0.08
#: What stood right beside a line says more about it than what stood further off.
_NEARNESS: Final = (3, 2, 1, 1)
_WORDS = re.compile(r"[^\W\d_]{2,}")
_NAME_PARTS = re.compile(r"[^\W_]+")
#: What changes in a title while it names the same thing: prices, discounts, counts.
_NOT_NAMES = re.compile(r"[$£€₹¥]\s?\d[\d.,]*|\d[\d.,]*\s?%|\d+[.,]\d[\d.,]*|\(\d+\)")
#: How far a field looks for the other facts of its thing.
_FACTS_WITHIN: Final = 12


@dataclass(frozen=True)
class Company:
    """What stands around each line of a page, worked out once."""

    page: Page

    @cached_property
    def shapes(self) -> list[str]:
        return [shape(line.text) for line in self.page.lines]

    @cached_property
    def _headings(self) -> dict[str, frozenset[str]]:
        return {line.heading: _words(line.heading) for line in self.page.lines}

    @cached_property
    def _first_shown(self) -> int:
        lines = self.page.lines
        return next((at for at, line in enumerate(lines) if not line.is_data), len(lines))

    @cached_property
    def _rows(self) -> dict[int, list[int]]:
        rows: dict[int, list[int]] = {}
        for at, line in enumerate(self.page.lines):
            if line.row >= 0 and not line.is_data:
                rows.setdefault(line.row, []).append(at)
        return rows

    def heading(self, at: int) -> frozenset[str]:
        return self._headings[self.page.lines[at].heading]

    def before(self, at: int) -> list[str]:
        """Return the lines before one, nearest last; for a field, the other facts of the same thing."""
        if self.page.lines[at].is_data:
            return self._facts(at)
        return self.shapes[max(self._first_shown, at - len(_NEARNESS)) : at]

    def after(self, at: int) -> list[str]:
        if self.page.lines[at].is_data:
            return []
        return self.shapes[at + 1 : at + 1 + len(_NEARNESS)]

    def beside(self, at: int) -> list[str]:
        row = self._rows.get(self.page.lines[at].row, [])
        return [self.shapes[other] for other in row if other != at]

    def _facts(self, at: int) -> list[str]:
        """Return the words among a field's sisters: its currency, its name, whether it is in stock."""
        lines, thing = self.page.lines, _thing_of(self.page.lines[at])
        around = range(max(0, at - _FACTS_WITHIN), min(len(lines), at + _FACTS_WITHIN + 1))
        return [
            self.shapes[other][:60]
            for other in around
            if other != at and _thing_of(lines[other]) == thing and "#" not in self.shapes[other]
        ]


def _thing_of(line: Line) -> str | None:
    """Return the path of the thing a field is a fact of; None for a line that is shown."""
    if not line.is_data:
        return None
    return line.path.rpartition(".")[0] or line.path.rpartition(":")[0]


@dataclass(frozen=True)
class Found:
    """The line most like a spot, and every line nobody could tell from it."""

    at: int
    likeness: float
    alike: tuple[int, ...]


def spot_at(company: Company, at: int, number: int = 0) -> WatchSpot:
    """Return a line as a spot to find again."""
    line = company.page.lines[at]
    spot = WatchSpot(
        text=line.text,
        path=line.path,
        names=sorted(line.names),
        heading=line.heading,
        before=company.before(at),
        after=company.after(at),
        beside=company.beside(at),
        number=number,
    )
    found = find(spot, company)
    twins = [company.page.lines[other].text for other in found.alike] if found else [line.text]
    return spot.model_copy(update={"alike": twins})


def find(spot: WatchSpot, company: Company) -> Found | None:
    """Find the line most like a spot; None on a page without any of its kind."""
    is_data, sought = is_field(spot.path), _Sought(spot)
    scored = [
        (sought.likeness(company, at), at)
        for at, line in enumerate(company.page.lines)
        if line.is_data == is_data
    ]
    if not scored:
        return None
    best, at = max(scored, key=lambda each: (each[0], -each[1]))
    alike = tuple(other for score, other in scored if score > best - _MARGIN)
    lines = company.page.lines
    # Among lines nobody could tell apart, the one that still says what was read.
    same = next((other for other in alike if lines[other].text == spot.text), at)
    return Found(same, best, alike)


def is_sure(spot: WatchSpot, found: Found | None, company: Company) -> bool:
    """Whether the line found is the spot beyond doubt and says the same, whatever number it holds now."""
    return is_there(spot, found, company) and (
        found is not None and company.shapes[found.at] == shape(spot.text)
    )


def are_all_sure(spots: Sequence[WatchSpot], page: Page) -> bool:
    """Whether every spot still stands on a page and says the same; no spots are not sure."""
    company = Company(page)
    return bool(spots) and all(is_sure(s, find(s, company), company) for s in spots)


def is_there(spot: WatchSpot, found: Found | None, company: Company) -> bool:
    """Whether a line surely stands where the spot stood, whatever it says now."""
    if found is None:
        return False
    lines = company.page.lines
    says_the_same = company.shapes[found.at] == shape(spot.text) or lines[found.at].is_data
    if found.likeness < (SURE if says_the_same else SURE - _OWN_WORDS):
        return False
    twins = [lines[other].text for other in found.alike]
    is_alone = len(twins) == 1 or twins == spot.alike
    return is_alone and is_same_name(spot.heading, lines[found.at].heading)


def is_same_name(one: str, other: str) -> bool:
    """Whether two titles name one thing: one may say more, neither may say something else."""
    first, second = _named(one), _named(other)
    return not first or not second or first <= second or second <= first


def is_called(one: str, other: str) -> bool:
    """Whether two titles are the same name, whatever prices and counts they carry."""
    return _named(one) == _named(other)


def number_of(spot: WatchSpot, text: str) -> float | None:
    """Return the watched number in a line, by its place among the line's numbers."""
    numbers = numbers_in(text)
    return numbers[spot.number] if spot.number < len(numbers) else None


class _Sought:
    """A spot's own words, worked out once for all the lines it is compared with."""

    def __init__(self, spot: WatchSpot) -> None:
        self._spot = spot
        self._shape = shape(spot.text)
        self._heading = _words(spot.heading)
        self._names = frozenset(spot.names)
        self._beside = frozenset(spot.beside)
        self._around = [
            *zip(reversed(spot.before), _NEARNESS, strict=False),
            *zip(spot.after, _NEARNESS, strict=False),
        ]

    def likeness(self, company: Company, at: int) -> float:
        """Return how alike a line is, from 0 to 1."""
        line, spot = company.page.lines[at], self._spot
        heading = _overlap(self._heading, company.heading(at))
        if line.is_data:
            if line.path != spot.path:
                return 0.0
            # The same field of a thing whose other facts changed (its currency) is not sure.
            return 0.5 + 0.2 * heading + 0.3 * (set(spot.before) == set(company.before(at)))
        rest = (
            0.2 * heading
            + 0.15 * _alike_paths(spot.path, line.path)
            + 0.08 * _overlap(self._names, line.names)
            + _OWN_WORDS * (company.shapes[at] == self._shape)
        )
        near = self._nearness(company.before(at) + company.after(at))
        if not self._beside:
            return 0.42 * near + rest
        beside = len(self._beside & set(company.beside(at))) / len(self._beside)
        return 0.22 * near + 0.2 * beside + rest

    def _nearness(self, around: Sequence[str]) -> float:
        """Return how much of what stood around the spot still does."""
        if not self._around:
            return 0.5 if around else 1.0
        left = Counter(around)
        kept = 0
        for words, weight in self._around:
            if left[words] > 0:
                left[words] -= 1
                kept += weight
        return kept / sum(weight for _, weight in self._around)


def _words(text: str) -> frozenset[str]:
    return frozenset(_WORDS.findall(text.casefold()))


def _named(text: str) -> frozenset[str]:
    """Return the words and model numbers of a title, without its prices and counts."""
    return frozenset(_NAME_PARTS.findall(_NOT_NAMES.sub(" ", text.casefold())))


def _overlap(one: frozenset[str], other: frozenset[str]) -> float:
    either = one | other
    return len(one & other) / len(either) if either else 1.0


@lru_cache(maxsize=100_000)
def _alike_paths(one: str, other: str) -> float:
    if one == other:
        return 1.0
    return SequenceMatcher(None, one.split("/"), other.split("/"), autojunk=False).ratio()
