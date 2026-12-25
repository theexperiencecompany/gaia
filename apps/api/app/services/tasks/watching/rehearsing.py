"""Trying a watch out before anyone relies on it: it must know its place again, and notice the event when it is made to happen."""

from dataclasses import replace
from datetime import datetime
from typing import Final

from app.constants.tasks import WatchTemplate
from app.models.task_models import WatchCondition
from app.models.watch_models import WatchPick, WatchSpot
from app.services.tasks.watching.list_look import entries_seen, fresh_entries
from app.services.tasks.watching.lists import Entry, EntryList, lists_on
from app.services.tasks.watching.looked import Watched, everything_on
from app.services.tasks.watching.numbers import NUMBER, numbers_in
from app.services.tasks.watching.page import Page
from app.services.tasks.watching.seen import Seen
from app.services.tasks.watching.spots import Company, are_all_sure, find, is_sure, number_of
from app.services.tasks.watching.value_look import passes

_NEW_TITLE: Final = "Something that was not here before"
_NEW_LINK: Final = "https://example.com/not-here-before"


def would_notice(watched: Watched, page: Page, now: datetime) -> bool:
    """Whether a watch reads its page the same twice, and sees what it waits for when it is put there."""
    pick = watched.memory.pick
    if watched.watch.template is WatchTemplate.NEW_ITEMS:
        return _notices_an_entry(pick, page, now)
    if not are_all_sure(pick.spots, page):
        return False
    if watched.watch.template is not WatchTemplate.THRESHOLD:
        return True
    return _notices_the_number(watched.watch.condition, pick.spots, page)


def _notices_the_number(condition: WatchCondition, spots: list[WatchSpot], page: Page) -> bool:
    """Put a number past the limit at every spot, and see that none is read as if nothing had happened.

    A spot no longer sure is noticed too: then the model looks.
    """
    if condition.value is None:
        return False
    step = max(1.0, abs(condition.value) * 0.1)
    past = condition.value + step if condition.direction == "above" else condition.value - step
    company = Company(page)
    changed = list(page.lines)
    for spot in spots:
        found = find(spot, company)
        if found is None:
            return False
        line = page.lines[found.at]
        changed[found.at] = replace(line, text=_with_number(line.text, spot.number, past))
    made = Company(replace(page, lines=tuple(changed)))
    for spot in spots:
        found = find(spot, made)
        if found is None or not is_sure(spot, found, made):
            continue
        if not passes(condition, number_of(spot, changed[found.at].text)):
            return False
    return True


def _with_number(text: str, which: int, number: float) -> str:
    """Write a number in the place of one in a text."""
    if which >= len(numbers_in(text)):
        return text
    at = list(NUMBER.finditer(text))[which]
    return f"{text[: at.start()]}{number:.2f}{text[at.end() :]}"


def _notices_an_entry(pick: WatchPick, page: Page, now: datetime) -> bool:
    """Put a new entry at the top of the list, and see that it alone is new; an empty list has to say it is."""
    if pick.spots:
        return are_all_sure(pick.spots, page)
    current = next((each for each in lists_on(page) if each.path == pick.list_path), None)
    if current is None:
        return False
    seen = Seen().with_these([*everything_on(page), *entries_seen(current.entries)], now)
    new = Entry(_NEW_TITLE, _NEW_LINK, _NEW_LINK)
    made = EntryList(current.path, (new, *current.entries))
    return fresh_entries(made, seen) == [new] and fresh_entries(current, seen) == []
