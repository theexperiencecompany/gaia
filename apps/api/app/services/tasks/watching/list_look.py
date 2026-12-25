"""A look at a list: which entries are new on it, and which of those are what was asked about."""

from collections.abc import Iterable, Sequence
from dataclasses import replace
from typing import Final

from app.constants.tasks import BlindReason
from app.models.watch_models import WatchPick, WatchSpot
from app.services.tasks.watching import questions
from app.services.tasks.watching.lists import (
    Entry,
    EntryList,
    by_title,
    lists_on,
    title_key,
)
from app.services.tasks.watching.looked import (
    LINK,
    TITLE,
    Finding,
    Look,
    Looking,
    Unproven,
)
from app.services.tasks.watching.page import Page
from app.services.tasks.watching.seen import Seen
from app.services.tasks.watching.spots import (
    Company,
    are_all_sure,
    is_same_name,
    spot_at,
)

#: Fewer known entries than this may be there by chance when the page is about something else now.
_SURELY_THE_LIST: Final = 2
#: An entry keeps the start of what stands with it; so much of a line tells it is one of those.
_ENOUGH_OF_IT: Final = 80


def list_seen(
    sight: questions.ListSight, page: Page, pick: WatchPick
) -> tuple[EntryList, list[WatchSpot]] | None:
    """Return the list the model saw, or where the page says it is empty; None when it saw neither."""
    if not sight.same_thing:
        return None
    named = questions.list_named(sight.which_list, lists_on(page))
    if named is not None:
        return named, []
    at = sight.empty_line
    if at is None or not 0 <= at < len(page.lines):
        return None
    return EntryList(pick.list_path or "", ()), [spot_at(Company(page), at)]


def entries_seen(entries: Iterable[Entry]) -> list[str]:
    """Return a watched list's own entries, as a watch remembers them."""
    entries = list(entries)
    return [
        *(LINK + entry.key for entry in entries),
        *(TITLE + title for title in by_title(entries)),
    ]


def has_known_entries(seen: Seen, page: Page) -> bool:
    """Whether a page has a list with entries of the watched one on it."""
    return any(
        sum(TITLE + title_key(entry.title) in seen for entry in each.entries) >= _SURELY_THE_LIST
        for each in lists_on(page)
    )


def fresh_entries(current: EntryList, seen: Seen) -> list[Entry]:
    """Return the entries of a list never seen before.

    A link tells one entry from another, so a second one with the same title is new. When the old
    titles all stand under new links, the site moved its links, and titles tell instead: where one
    is there more often than before, each entry called that may be the new one.
    """
    named = by_title(current.entries).items()
    more = {title_key(entry.title) for title, entry in named if TITLE + title not in seen}
    called = {entry for entry in current.entries if title_key(entry.title) not in more}
    linked = {entry for entry in current.entries if LINK + entry.key in seen}
    has_moved = len(called) >= _SURELY_THE_LIST and len(called & linked) * 4 <= len(called)
    old = called if has_moved else linked
    return [entry for entry in current.entries if entry not in old]


class ListLook(Looking):
    """A look at a list: posts, jobs, releases, listings."""

    async def take(self) -> Look:
        pick = self.memory.pick
        current = self._known(lists_on(self.page, at_least=1))
        if current is not None:
            return await self._read(current)
        if is_same_name(pick.title, self.page.title) and are_all_sure(pick.spots, self.page):
            return await self._read(EntryList(pick.list_path or "", ()), pick.spots)
        if self._is_puzzling_still():
            return Unproven(BlindReason.PAGE_CHANGED, "", self.memory)
        sight = await questions.find_the_list(self.user_id, self.watch, pick, self.page)
        found = list_seen(sight, self.page, pick)
        if found is None:
            return self._unproven(BlindReason.PAGE_CHANGED, sight.why)
        return await self._read(*found)

    def _known(self, lists: list[EntryList]) -> EntryList | None:
        """Return the list that still holds entries seen on it before; None when none does."""
        if not lists:
            return None
        pick = self.memory.pick
        counted = [
            (self._titles_known(x), self._links_known(x), x.path == pick.list_path) for x in lists
        ]
        titles, links, is_there = best = max(counted)
        current = lists[counted.index(best)]
        is_about_it = is_same_name(pick.title, self.page.title)
        if titles >= min(_SURELY_THE_LIST, len(current.entries)) or (titles and is_about_it):
            return current
        # A list that was empty has no old entries to be known by, only its place.
        is_known = links > 0 or bool(pick.spots)
        return current if is_known and is_there and is_about_it else None

    def _titles_known(self, each: EntryList) -> int:
        return sum(TITLE + title_key(entry.title) in self.seen for entry in each.entries)

    def _links_known(self, each: EntryList) -> int:
        return sum(LINK + entry.key in self.seen for entry in each.entries)

    async def _read(self, current: EntryList, says_empty: Sequence[WatchSpot] = ()) -> Look:
        """Read the list; says_empty is where the page says that nothing is on it."""
        fresh = fresh_entries(current, self.seen)
        reads = f"{len(current.entries)} there now"
        pick = WatchPick(
            title=self.page.title, spots=list(says_empty), list_path=current.path or None
        )
        is_outrun = len(fresh) == len(current.entries) > _SURELY_THE_LIST
        sure, may_be = await self._that_count(fresh)
        finding = _entries_found(sure, may_be)
        waiting: list[int] = []
        if finding is None:
            finding, waiting = await self._news(reads, self._lines_of(fresh))
        self.memory = self.memory.model_copy(update={"pick": pick})
        ended = self._proven(reads, finding, waiting=waiting)
        seen = ended.seen.with_these(entries_seen(current.entries), self.now)
        return replace(ended, seen=seen, is_outrun=is_outrun)

    async def _that_count(self, fresh: list[Entry]) -> tuple[list[Entry], list[Entry]]:
        """Return the fresh entries that are what was asked about, and those that may be."""
        if self.condition.counts is None:
            return fresh, []
        sure: list[Entry] = []
        may_be: list[Entry] = []
        for start in range(0, len(fresh), questions.ENTRIES_ASKED):
            some = fresh[start : start + questions.ENTRIES_ASKED]
            counted, unsure = await questions.which_count(self.user_id, self.watch, some)
            sure += counted
            may_be += unsure
        return sure, may_be

    def _lines_of(self, fresh: list[Entry]) -> list[int]:
        """Return the lines that belong to fresh entries, which were asked about already."""
        keys = {entry.key for entry in fresh}
        said = [text for entry in fresh for text in (entry.title, entry.detail)]
        return [
            at
            for at, line in enumerate(self.page.lines)
            if line.link in keys or any(line.text[:_ENOUGH_OF_IT] in text for text in said)
        ]


def _entries_found(sure: list[Entry], may_be: list[Entry]) -> Finding | None:
    if not sure and not may_be:
        return None
    entries = (*sure, *may_be)
    doubt = None if sure else "it may not be exactly what you meant"
    return Finding("; ".join(entry.title for entry in entries), entries, doubt)
