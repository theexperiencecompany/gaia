"""Trying a watch out before anyone relies on it: it must know its place again, and notice the event when it is made to happen."""

from collections.abc import Sequence
from dataclasses import replace
from typing import Final

from app.constants.tasks import WatchTemplate
from app.models.task_models import WatchCondition
from app.models.watch_models import WatchPick, WatchSpot
from app.services.tasks.watching.lists import lists_on
from app.services.tasks.watching.looked import Watched
from app.services.tasks.watching.numbers import NUMBER, numbers_in
from app.services.tasks.watching.page import Page
from app.services.tasks.watching.spots import Company, are_all_sure, find, is_sure, number_of
from app.services.tasks.watching.value_look import passes

#: How far past the limit the number is that a watch is tried out with.
_PAST_BY: Final = 1.0


def would_notice(watched: Watched, page: Page) -> bool:
    """Whether a watch finds its place again on the page it was made on, and sees what it waits for there."""
    pick = watched.memory.pick
    if watched.watch.template is WatchTemplate.NEW_ITEMS:
        return _has_the_list(pick, page)
    if watched.watch.template is WatchTemplate.THRESHOLD:
        return _notices_the_number(watched.watch.condition, pick.spots, page)
    return are_all_sure(pick.spots, page)


def _notices_the_number(condition: WatchCondition, spots: Sequence[WatchSpot], page: Page) -> bool:
    """Put a number past the limit at every spot, and see that none is read as if nothing had happened.

    A spot no longer sure is noticed too: then the model looks.
    """
    if condition.value is None or not are_all_sure(spots, page):
        return False
    past = condition.value + (_PAST_BY if condition.direction == "above" else -_PAST_BY)
    company, changed = Company(page), list(page.lines)
    for spot in spots:
        found = find(spot, company)
        if found is not None:
            line = page.lines[found.at]
            changed[found.at] = replace(line, text=_with_number(line.text, spot.number, past))
    made = Company(replace(page, lines=tuple(changed)))
    return all(_is_noticed(condition, spot, made) for spot in spots)


def _is_noticed(condition: WatchCondition, spot: WatchSpot, made: Company) -> bool:
    found = find(spot, made)
    if found is None or not is_sure(spot, found, made):
        return True
    return passes(condition, number_of(spot, made.page.lines[found.at].text))


def _with_number(text: str, which: int, number: float) -> str:
    """Write a number in the place of one in a text."""
    if which >= len(numbers_in(text)):
        return text
    at = list(NUMBER.finditer(text))[which]
    return f"{text[: at.start()]}{number:.2f}{text[at.end() :]}"


def _has_the_list(pick: WatchPick, page: Page) -> bool:
    """Whether the list is there; an empty one has to say that it is."""
    if pick.spots:
        return are_all_sure(pick.spots, page)
    return any(each.path == pick.list_path for each in lists_on(page))
