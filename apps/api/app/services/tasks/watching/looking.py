"""One look at a watched page: is it still the right thing, and did what was asked for happen?

Code answers both as long as the page looks the way it did when it was last sure, which costs
nothing. In doubt it asks the model, whose answer counts only for lines the page really has. A
look ends proven, with or without something to tell, or unproven, with the reason. It never ends
in a guess, and a disagreement never ends in silence.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import blake2b
import re
from typing import Final, override

from app.constants.tasks import BlindReason, WatchTemplate
from app.models.task_models import TaskWatch, WatchCondition
from app.models.watch_models import WatchMemory, WatchPick, WatchSpot
from app.services.tasks.watching import questions
from app.services.tasks.watching.lists import (
    Entry,
    EntryList,
    counted_titles,
    lists_on,
    title_key,
)
from app.services.tasks.watching.numbers import (
    currency_in,
    currency_of,
    is_same_number,
    numbers_in,
)
from app.services.tasks.watching.page import Page, is_field
from app.services.tasks.watching.seen import Seen
from app.services.tasks.watching.spots import (
    LIKELY,
    SURE,
    Company,
    Found,
    are_all_sure,
    find,
    is_called,
    is_same_name,
    is_sure,
    is_there,
    number_of,
    spot_at,
)

#: The most lines a watch reads one value from: what the page shows, and what it says in its data.
SPOTS_MAX: Final = 4
#: How many numbers of a new line are held against the limit.
_NUMBERS_JUDGED: Final = 4
_CROSSED_OUT = re.compile(r"~[^~]*~")
#: Lines new elsewhere are asked about at once; when they keep meaning nothing, less and less often.
_FIRST_GAP: Final = timedelta(hours=1)
_LONGEST_GAP: Final = timedelta(days=1)
_FINGERPRINT_LINES: Final = 400
#: A page as served and as drawn, today's and yesterday's.
_PUZZLES_KEPT: Final = 4
#: What each kind of thing seen is kept under.
_LINE, _LINK, _TITLE = "line:", "link:", "title:"
#: A rate that moved this little between two reads is one rate, still moving.
_STILL_MOVING: Final = 0.02
#: Fewer known entries than this may be there by chance when the page is about something else now.
_SURELY_THE_LIST: Final = 2


@dataclass(frozen=True, slots=True)
class Finding:
    """What a look has to tell."""

    #: What the page says, in its own words.
    text: str
    entries: tuple[Entry, ...] = ()
    #: The page contradicts itself, or an entry only may be it: told with the doubt, never dropped.
    doubt: str | None = None
    is_over: bool = False


@dataclass(frozen=True, slots=True)
class Proven:
    """A look that was surely at the right thing."""

    memory: WatchMemory
    seen: Seen
    #: What it reads now, as the user sees it on the task.
    value: str | None = None
    finding: Finding | None = None
    #: Every entry had changed since the last look, so some may have come and gone in between.
    is_outrun: bool = False


@dataclass(frozen=True, slots=True)
class Unproven:
    """A look that could not tell, and why, in plain words."""

    reason: BlindReason
    why: str
    memory: WatchMemory


Look = Proven | Unproven


@dataclass(frozen=True)
class Watched:
    """A watch as a look needs it."""

    user_id: str
    watch: TaskWatch
    memory: WatchMemory
    seen: Seen


async def look(watched: Watched, page: Page, now: datetime) -> Look:
    """Look at a page once for a watch."""
    if watched.watch.template is WatchTemplate.NEW_ITEMS:
        return await _ListLook(watched, page, now).take()
    return await _ValueLook(watched, page, now).take()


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


def everything_on(page: Page) -> Iterable[str]:
    """Return what a page has now, as a watch remembers having seen it."""
    yield from (_LINE + line.text.casefold() for line in page.lines)
    yield from (_LINK + line.link for line in page.lines if line.link)
    yield from (_LINK + entry.key for each in lists_on(page) for entry in each.entries)


def entries_seen(entries: Iterable[Entry]) -> list[str]:
    """Return a watched list's own entries, as a watch remembers them."""
    entries = list(entries)
    return [
        *(_LINK + entry.key for entry in entries),
        *(_TITLE + title for title in counted_titles(entries)),
    ]


def has_known_entries(seen: Seen, page: Page) -> bool:
    """Whether a page has a list with entries of the watched one on it."""
    return any(
        sum(_TITLE + title_key(entry.title) in seen for entry in each.entries) >= _SURELY_THE_LIST
        for each in lists_on(page)
    )


def fresh_entries(current: EntryList, seen: Seen) -> list[Entry]:
    """Return the entries of a list never seen before.

    A link tells one entry from another, so a second one with the same title is new. When the old
    titles all stand under new links, the site moved its links, and titles tell instead: where one
    is there more often than before, each entry called that may be the new one.
    """
    counted = counted_titles(current.entries)
    more = {title.rpartition("#")[0] for title in counted if _TITLE + title not in seen}
    titles = [
        _TITLE + title in seen and title_key(entry.title) not in more
        for title, entry in zip(counted, current.entries, strict=True)
    ]
    links = [_LINK + entry.key in seen for entry in current.entries]
    still = sum(a and b for a, b in zip(titles, links, strict=True))
    has_moved = sum(titles) >= _SURELY_THE_LIST and still <= sum(titles) // 4
    is_old = titles if has_moved else links
    return [entry for entry, old in zip(current.entries, is_old, strict=True) if not old]


def says_the_same(watch: TaskWatch, one: Proven, other: Proven) -> bool:
    """Whether two looks at one source at one time saw the same, the second one nothing to tell."""
    if other.finding is not None:
        return False
    if watch.template is not WatchTemplate.THRESHOLD:
        return watch.template is WatchTemplate.NEW_ITEMS or _is_same_text(
            one.value or "", other.value or ""
        )
    was, now = numbers_in(one.value or ""), numbers_in(other.value or "")
    return bool(was) and bool(now) and abs(now[0] - was[0]) <= abs(was[0]) * _STILL_MOVING


def passes(condition: WatchCondition, number: float | None) -> bool:
    """Whether a number is on the side of the limit that was asked for."""
    if number is None or condition.value is None:
        return False
    is_above = condition.direction == "above"
    return number > condition.value if is_above else number < condition.value


def currency_at(spot: WatchSpot) -> str | None:
    """Return the currency of a watched number: its own, or the one the page's data names beside it."""
    own = currency_of(spot.text, spot.number)
    if own is not None or not is_field(spot.path):
        return own
    return next((sign for x in spot.before if len(x) < 5 and (sign := currency_in(x))), None)


def has_number(text: str, value: str | None) -> bool:
    """Whether a line says the number quoted, however either writes it."""
    quoted = numbers_in(value or "")
    return bool(quoted) and any(is_same_number(n, quoted[0]) for n in numbers_in(text))


def number_at(text: str, value: str | None) -> int:
    """Return which number of a line is the one quoted; the first when none is."""
    quoted = numbers_in(value or "")
    if not quoted:
        return 0
    numbers = numbers_in(text)
    return next((at for at, n in enumerate(numbers) if is_same_number(n, quoted[0])), 0)


def spots_for(page: Page, lines: Sequence[int], number: int | None) -> list[WatchSpot]:
    """Return the spots to read a value from: the main line, and those that say the same.

    number is which of the main line's numbers is watched; None watches its words.
    """
    company = Company(page)
    main = spot_at(company, lines[0], number or 0)
    if number is None:
        return [main, *(spot_at(company, at) for at in lines[1:SPOTS_MAX])]
    reads = number_of(main, main.text)
    spots = [main]
    for at in lines[1:SPOTS_MAX]:
        numbers = enumerate(numbers_in(page.lines[at].text))
        same = next((k for k, n in numbers if reads is not None and is_same_number(n, reads)), None)
        if same is not None:
            spots.append(spot_at(company, at, same))
    return spots


def shown_value(text: str) -> str:
    """Return a line as it is told: without what the page crosses out."""
    return " ".join(_CROSSED_OUT.sub(" ", text).split()) or text


def _fingerprint(page: Page, now: datetime) -> str:
    """Name a page by what it says, its numbers left out; a page that puzzles is asked about again a day later."""
    shapes = Company(page).shapes[:_FINGERPRINT_LINES]
    said = "\n".join([page.title, now.date().isoformat(), *shapes])
    return blake2b(said.encode("utf-8", "replace"), digest_size=12).hexdigest()


class _Looking:
    """What a look at a value and a look at a list share."""

    def __init__(self, watched: Watched, page: Page, now: datetime) -> None:
        self.user_id, self.watch = watched.user_id, watched.watch
        self.memory, self.seen = watched.memory, watched.seen
        self.page, self.now = page, now
        self.condition = watched.watch.condition

    def _proven(
        self,
        value: str | None,
        finding: Finding | None = None,
        *,
        is_true: bool = False,
        waiting: Iterable[int] = (),
    ) -> Proven:
        """End a look that was at the right thing, remembering all the page has but what still waits to be asked about."""
        later = {_LINE + self.page.lines[at].text.casefold() for at in waiting}
        things = [thing for thing in everything_on(self.page) if thing not in later]
        memory = self.memory.model_copy(update={"is_true": is_true, "puzzled_by": []})
        return Proven(memory, self.seen.with_these(things, self.now), value, finding)

    def _unproven(self, reason: BlindReason, why: str) -> Unproven:
        """End a look that could not tell, remembering the page so it is not asked about again today."""
        puzzled = [_fingerprint(self.page, self.now), *self.memory.puzzled_by][:_PUZZLES_KEPT]
        return Unproven(reason, why, self.memory.model_copy(update={"puzzled_by": puzzled}))

    def _is_puzzling_still(self) -> bool:
        return _fingerprint(self.page, self.now) in self.memory.puzzled_by

    async def _news(self, reads: str, taken: Iterable[int]) -> tuple[Finding | None, list[int]]:
        """Ask about lines never seen before that are not where the watch reads.

        Return what they say happened, and the lines left for later: asking waits longer each time
        it was for nothing, so a page that changes all day costs a question a day.
        """
        known = set(taken)
        new = [
            at
            for at, line in enumerate(self.page.lines)
            if at not in known
            and _LINE + line.text.casefold() not in self.seen
            and self._could_matter(line.text)
        ]
        if not new:
            return None, []
        if self.memory.ask_after is not None and self.now < self.memory.ask_after:
            return None, new
        said = await questions.is_it_news(self.user_id, self.watch, self.page, reads, new)
        if said.happened:
            is_named = said.line in new
            text = self.page.lines[said.line if said.line in new else new[0]].text
            return Finding(shown_value(text), doubt=None if is_named else said.why), []
        self._ask_less_often()
        return None, new[questions.NEWS_ASKED :]

    def _could_matter(self, text: str) -> bool:
        del text
        return True

    def _ask_less_often(self) -> None:
        asked = self.memory.asked_at
        gap = timedelta(minutes=self.memory.ask_gap_minutes)
        if asked is not None and self.now - asked <= _LONGEST_GAP + _FIRST_GAP:
            gap = min(max(gap * 2, _FIRST_GAP), _LONGEST_GAP)
        else:
            gap = timedelta(0)
        self.memory = self.memory.model_copy(
            update={
                "ask_gap_minutes": int(gap.total_seconds() // 60),
                "asked_at": self.now,
                "ask_after": self.now + gap,
            }
        )


class _ValueLook(_Looking):
    """A look at a value: a price, a rate, a status."""

    async def take(self) -> Look:
        pick, company = self.memory.pick, Company(self.page)
        found = [(spot, find(spot, company)) for spot in pick.spots]
        is_it = is_sure if self._is_number else is_there
        sure = [(s, f) for s, f in found if f is not None and is_it(s, f, company)]
        if not self._is_about_the_same(found):
            return await self._doubted("The page names something else now.", found)
        if len(sure) < len(found):
            return await self._doubted("Where it was read looks different now.", found)
        return await self._read([(spot, at.at) for spot, at in sure], found)

    def _is_about_the_same(self, found: "_Finds") -> bool:
        """Whether the page still names what it did: its title or the heading may say more now, not both.

        "Desk" that becomes "Desk lamp" in both is another thing.
        """
        title, lines = self.memory.pick.title, self.page.lines
        if is_called(title, self.page.title):
            return True
        return is_same_name(title, self.page.title) and any(
            s.heading and f is not None and is_called(s.heading, lines[f.at].heading)
            for s, f in found
        )

    async def _read(self, sure: list[tuple[WatchSpot, int]], found: "_Finds") -> Look:
        """Read a value whose every spot is where it was."""
        main, at = sure[0]
        text = self.page.lines[at].text
        says_as_before = all(_is_same_text(s.text, self.page.lines[line].text) for s, line in sure)
        if says_as_before and self.memory.is_true:
            return self._proven(shown_value(text), is_true=True)
        if self._is_number:
            numbers = [number_of(spot, self.page.lines[line].text) for spot, line in sure]
            first = numbers[0]
            if first is None or any(n is None or not is_same_number(first, n) for n in numbers):
                return await self._doubted("Lines that used to say the same no longer do.", found)
            if passes(self.condition, first):
                self._keep([line for _, line in sure], main.number)
                return self._happened(Finding(shown_value(text)))
        elif not says_as_before:
            return await self._changed(sure, found)
        finding, waiting = await self._news(text, [line for _, line in sure])
        self._keep([line for _, line in sure], main.number)
        if finding is not None:
            return self._happened(finding)
        return self._proven(shown_value(text), waiting=waiting)

    async def _changed(self, sure: list[tuple[WatchSpot, int]], found: "_Finds") -> Look:
        """Decide what a status that reads another way means."""
        changed = [
            self.page.lines[line].text
            for spot, line in sure
            if not _is_same_text(spot.text, self.page.lines[line].text)
        ]
        said = changed[0]
        is_over = any(_is_same_text(said, final) for final in self.condition.final_states)
        target = self.condition.target
        if target is None or is_over or _is_same_text(said, target):
            self._keep([line for _, line in sure], 0)
            return self._happened(Finding(shown_value(said), is_over=is_over), is_news=True)
        return await self._doubted("What it says there has changed.", found)

    async def _doubted(self, doubt: str, found: "_Finds") -> Look:
        """Have the model look where code is in doubt, and hold its answer against the page."""
        if self._is_puzzling_still():
            return Unproven(BlindReason.PAGE_CHANGED, "", self.memory)
        lines = self.page.lines
        likely = [(s, f) for s, f in found if f is not None and f.likeness >= LIKELY]
        told = [
            doubt,
            *(
                f"Where it said {spot.text[:80]!r}, the likeliest line now is {f.at}: {lines[f.at].text[:80]!r}."
                for spot, f in likely
            ),
        ]
        headings = [at for at, line in enumerate(lines) if line.path.rpartition("/")[2] == "h1"]
        sight = await questions.look_again(
            self.user_id,
            self.watch,
            self.memory.pick,
            self.page,
            doubt="\n".join(told),
            about=[*headings[:3], *(f.at for _, f in likely)],
        )
        named = [at for at in dict.fromkeys(sight.lines) if 0 <= at < len(lines)]
        if not named and sight.happened == "no":
            named = [f.at for _, f in likely if f.likeness >= SURE]
        if not sight.same_thing or not named or sight.happened == "cannot_tell":
            return self._unproven(BlindReason.PAGE_CHANGED, sight.why)
        return (
            self._seen_number(sight, named) if self._is_number else self._seen_state(sight, named)
        )

    def _seen_state(self, sight: questions.Sight, named: list[int]) -> Look:
        self._keep(named, 0)
        text = shown_value(self.page.lines[named[0]].text)
        if sight.happened == "no":
            # Judged with all the page says now, so whatever it says from here on is new: a price
            # that was no use while it was sold out may be the one.
            here = Seen().with_these(everything_on(self.page), self.now)
            return Proven(self._proven(text).memory, here, text)
        doubt = sight.why if sight.happened == "mixed" else None
        return self._happened(Finding(text, doubt=doubt, is_over=sight.is_over))

    def _seen_number(self, sight: questions.Sight, named: list[int]) -> Look:
        """Hold a price the model saw against the page: its own number, its currency and its side of the limit."""
        lines, happened = self.page.lines, sight.happened != "no"
        is_mixed = sight.happened == "mixed"
        says = [at for at in named if has_number(lines[at].text, sight.value)]
        if is_mixed:
            says = [at for at in named if self._passing(lines[at].text) is not None]
        if not says:
            return self._seen_in_words(sight, named)
        at = says[0]
        passing = self._passing(lines[at].text) if is_mixed else None
        number = number_at(lines[at].text, sight.value) if passing is None else passing
        currency = currency_at(spot_at(Company(self.page), at, number))
        unit = currency_in(self.condition.unit or "")
        if unit is not None and currency not in (None, unit):
            why = f"it shows the price in {currency} now, not in {unit}"
            return self._unproven(BlindReason.PAGE_CHANGED, why)
        if passes(self.condition, numbers_in(lines[at].text)[number]) is not happened:
            return self._unproven(BlindReason.PAGE_CHANGED, sight.why)
        self._keep([at, *(other for other in named if other != at)], number)
        text = shown_value(lines[at].text)
        if not happened:
            return self._proven(text)
        return self._happened(Finding(text, doubt=sight.why if is_mixed else None))

    def _seen_in_words(self, sight: questions.Sight, named: list[int]) -> Look:
        """Tell what is said without a number, like "free" or "no open issues", with a doubt: code can't compare it."""
        says = [at for at in named if not numbers_in(self.page.lines[at].text)]
        quoted = numbers_in(sight.value or "")
        if sight.happened == "no" or not says or (quoted and quoted[0]):
            return self._unproven(BlindReason.PAGE_CHANGED, sight.why)
        self._keep(says, 0)
        return self._happened(Finding(shown_value(self.page.lines[says[0]].text), doubt=sight.why))

    def _passing(self, text: str) -> int | None:
        """Return which number of a line passes the limit; None when none does."""
        numbers = enumerate(numbers_in(text))
        return next((at for at, number in numbers if passes(self.condition, number)), None)

    def _happened(self, finding: Finding, *, is_news: bool = False) -> Proven:
        """End a look at which what was asked for is true; what was true before was told before."""
        is_told = self.memory.is_true and not is_news
        return self._proven(finding.text, None if is_told else finding, is_true=True)

    def _keep(self, lines: list[int], number: int) -> None:
        """Remember the lines read as they stand now, number being the watched one of the first."""
        spots = spots_for(self.page, lines, number if self._is_number else None)
        pick = WatchPick(title=self.page.title, spots=spots)
        self.memory = self.memory.model_copy(update={"pick": pick})

    @property
    def _is_number(self) -> bool:
        return self.watch.template is WatchTemplate.THRESHOLD

    @override
    def _could_matter(self, text: str) -> bool:
        """Whether a new line could be the event: for a price, only one with a number past the limit."""
        if not self._is_number:
            return True
        unit = currency_in(self.condition.unit or "")
        return any(
            number > 0
            and passes(self.condition, number)
            and (unit is None or currency_of(text, at) == unit)
            for at, number in enumerate(numbers_in(text)[:_NUMBERS_JUDGED])
        )


_Finds = list[tuple[WatchSpot, Found | None]]


def _is_same_text(one: str, other: str) -> bool:
    return title_key(one) == title_key(other)


class _ListLook(_Looking):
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
        return sum(_TITLE + title_key(entry.title) in self.seen for entry in each.entries)

    def _links_known(self, each: EntryList) -> int:
        return sum(_LINK + entry.key in self.seen for entry in each.entries)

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
        return Proven(ended.memory, seen, reads, finding, is_outrun=is_outrun)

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
        said = "\n".join(f"{entry.title}\n{entry.detail}" for entry in fresh)
        return [
            at
            for at, line in enumerate(self.page.lines)
            if line.link in keys or (bool(fresh) and line.text[:80] in said)
        ]


def _entries_found(sure: list[Entry], may_be: list[Entry]) -> Finding | None:
    if not sure and not may_be:
        return None
    entries = (*sure, *may_be)
    doubt = None if sure else "it may not be exactly what you meant"
    return Finding("; ".join(entry.title for entry in entries), entries, doubt)
