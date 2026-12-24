"""Deciding what a reading means, with plain code: nothing, a change to tell, or a source out of sight."""

from collections.abc import Collection
from dataclasses import dataclass, field
import re

from app.constants.tasks import WatchTemplate
from app.models.task_models import TaskWatch, WatchCondition
from app.services.tasks.watching.sources import Item, Seen

_NUMBER = re.compile(
    r"([-+−]?)(\d{1,3}(?:[ '’\u00a0\u202f]\d{3})+(?:[.,]\d+)?|\d(?:[\d.,]*\d)?)(?!\d)"
)
_MINUS = frozenset("-−")
_LAST_MARK = re.compile(r"[.,](?=\d*$)")
_MARKS = str.maketrans("", "", ".,")
#: Money written where a point groups thousands: "1.299 €" is not one euro thirty.
_POINT_GROUPS = re.compile(r"€|R\$|\bkr\b|₺|\bEUR\b|\bBRL\b", re.IGNORECASE)
_SEPARATORS = str.maketrans("", "", "'’\u00a0\u202f ")
_THOUSANDS = 3


@dataclass(frozen=True)
class Verdict:
    """What a watch does after a check, and what it remembers."""

    #: The change to tell, in a line; None when there is nothing to.
    told: str | None = None
    #: The new things on a list, when that is what it watches.
    items: tuple[Item, ...] = ()
    #: Nothing more can happen here, so the watch is over.
    is_final: bool = False
    #: A change that must be read once more before anyone hears of it.
    needs_second_read: bool = False
    #: Every key now on the list, to remember as seen.
    keys: frozenset[str] = field(default_factory=frozenset)


def judge(watch: TaskWatch, seen: Seen, known: Collection[str]) -> Verdict:
    """Compare a reading with what was last known; the same change is only ever told once."""
    if watch.template is WatchTemplate.NEW_ITEMS:
        return _new_items(watch, seen.items, known)
    now = seen.value
    if now is None or not _is_change(watch, now):
        return Verdict()
    if watch.confirm_twice and not _agrees(watch, now):
        return Verdict(needs_second_read=True)
    return Verdict(told=_told(watch, now), is_final=_ends(watch.condition, now))


def _new_items(watch: TaskWatch, items: tuple[Item, ...], known: Collection[str]) -> Verdict:
    keys = frozenset(item.key for item in items)
    fresh = tuple(
        {
            item.key: item
            for item in items
            if item.key not in known and _is_about(watch.condition.about, item.title)
        }.values()
    )
    if not fresh:
        return Verdict(keys=keys)
    names = "; ".join(item.title for item in fresh[:5])
    more = f" and {len(fresh) - 5} more" if len(fresh) > 5 else ""
    return Verdict(told=f"{watch.source.label}: {names}{more}", items=fresh, keys=keys)


def _is_about(words: Collection[str], title: str) -> bool:
    said = title.casefold()
    return not words or any(word.casefold() in said for word in words)


def _is_change(watch: TaskWatch, now: str) -> bool:
    before, wanted = watch.last_value, watch.condition
    if watch.template is WatchTemplate.THRESHOLD:
        passes = _passes(wanted, now)
        return passes and (before is None or not _passes(wanted, before))
    if before is None or _same(before, now):
        return False
    if watch.template is WatchTemplate.UPTIME:
        return True
    return wanted.target is None or _same(now, wanted.target) or _ends(wanted, now)


def _agrees(watch: TaskWatch, now: str) -> bool:
    """Whether the read before this one saw the same change."""
    first = watch.unconfirmed_value
    if first is None:
        return False
    if watch.template is WatchTemplate.THRESHOLD:
        # Two prices under the limit agree, even if they are not the same price.
        return _passes(watch.condition, first)
    return _same(first, now)


def _passes(wanted: WatchCondition, value: str) -> bool:
    number = number_in(value)
    if number is None or wanted.value is None:
        return False
    return number > wanted.value if wanted.direction == "above" else number < wanted.value


def _ends(wanted: WatchCondition, now: str) -> bool:
    return any(_same(now, final) for final in wanted.final_states)


def _same(one: str, other: str) -> bool:
    return " ".join(one.casefold().split()) == " ".join(other.casefold().split())


def _told(watch: TaskWatch, now: str) -> str:
    before = f" (was {watch.last_value})" if watch.last_value else ""
    return f"{watch.source.label}: {now}{before}"


def number_in(text: str) -> float | None:
    """Read the first number in a text the way a person does, whatever its currency and separators.

    The last separator is the decimal point, unless it groups thousands: a comma before three
    digits does, a point only next to money written that way.
    """
    found = _NUMBER.search(text)
    if found is None:
        return None
    sign, digits = found.groups()
    size = _size(digits.translate(_SEPARATORS), text)
    return -size if sign in _MINUS else size


def _size(digits: str, text: str) -> float:
    last = _LAST_MARK.search(digits)
    if last is None:
        return float(digits)
    mark, whole, after = last.group(), digits[: last.start()], digits[last.end() :]
    groups = digits.count(mark) > 1 or (
        len(after) == _THOUSANDS
        and whole.isdigit()
        and whole != "0"
        and (mark == "," or _POINT_GROUPS.search(text) is not None)
    )
    if groups:
        return float(digits.translate(_MARKS))
    return float(f"{whole.translate(_MARKS)}.{after}")
