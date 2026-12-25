"""A look at a value: a price passes a limit, or a status becomes what was asked for.

Code settles it as long as the line stands where it did and says it the same way. In doubt it
asks the model, whose answer counts only for lines and numbers the page really has.
"""

from collections.abc import Sequence
from dataclasses import replace
from typing import Final, override

from app.constants.tasks import BlindReason, WatchTemplate
from app.models.task_models import WatchCondition
from app.models.watch_models import WatchPick, WatchSpot
from app.services.tasks.watching import questions
from app.services.tasks.watching.lists import title_key
from app.services.tasks.watching.looked import (
    Finding,
    Look,
    Looking,
    Proven,
    Unproven,
    everything_on,
    shown_value,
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
#: How much of a line, and how many of a page's headings, the model is reminded of.
_QUOTED: Final = 80
_HEADINGS_SHOWN: Final = 3
#: The longest field that is a currency and nothing else.
_CURRENCY_CHARS: Final = 4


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
    return next(
        (sign for x in spot.before if len(x) <= _CURRENCY_CHARS and (sign := currency_in(x))), None
    )


def has_number(text: str, value: str | None) -> bool:
    """Whether a line says the number quoted, however either writes it."""
    quoted = numbers_in(value)
    return bool(quoted) and any(is_same_number(n, quoted[0]) for n in numbers_in(text))


def number_at(text: str, value: str | None) -> int:
    """Return which number of a line is the one quoted; the first when none is."""
    quoted = numbers_in(value)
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


class ValueLook(Looking):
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
        says_as_before = all(is_same_text(s.text, self.page.lines[line].text) for s, line in sure)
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
            if not is_same_text(spot.text, self.page.lines[line].text)
        ]
        said = changed[0]
        is_over = any(is_same_text(said, final) for final in self.condition.final_states)
        target = self.condition.target
        if target is None or is_over or is_same_text(said, target):
            self._keep([line for _, line in sure])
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
                f"Where it said {spot.text[:_QUOTED]!r}, the likeliest line now is {f.at}: {lines[f.at].text[:_QUOTED]!r}."
                for spot, f in likely
            ),
        ]
        headings = [at for at, line in enumerate(lines) if line.is_headline]
        sight = await questions.look_again(
            self.user_id,
            self.watch,
            self.memory.pick,
            self.page,
            doubt="\n".join(told),
            about=[*headings[:_HEADINGS_SHOWN], *(f.at for _, f in likely)],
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
        self._keep(named)
        text = shown_value(self.page.lines[named[0]].text)
        if sight.happened == "no":
            # Judged with all the page says now, so whatever it says from here on is new: a price
            # that was no use while it was sold out may be the one.
            here = Seen().with_these(everything_on(self.page), self.now)
            return replace(self._proven(text), seen=here)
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
        unit = currency_in(self.condition.unit)
        if unit is not None and currency not in (None, unit):
            why = f"it shows the price in {currency} now, not in {unit}"
            return self._unproven(BlindReason.PAGE_CHANGED, why)
        has_passed = passes(self.condition, numbers_in(lines[at].text)[number])
        if happened and not has_passed:
            return self._unproven(BlindReason.PAGE_CHANGED, sight.why)
        self._keep([at, *(other for other in named if other != at)], number)
        text = shown_value(lines[at].text)
        if not has_passed:
            return self._proven(text)
        # The number passes though the model says it is not it (a member price): theirs to judge.
        return self._happened(Finding(text, doubt=None if sight.happened == "yes" else sight.why))

    def _seen_in_words(self, sight: questions.Sight, named: list[int]) -> Look:
        """Tell what is said without a number, like "free" or "no open issues", with a doubt: code can't compare it."""
        says = [at for at in named if not numbers_in(self.page.lines[at].text)]
        quoted = numbers_in(sight.value)
        if sight.happened == "no" or not says or (quoted and quoted[0]):
            return self._unproven(BlindReason.PAGE_CHANGED, sight.why)
        self._keep(says)
        return self._happened(Finding(shown_value(self.page.lines[says[0]].text), doubt=sight.why))

    def _passing(self, text: str) -> int | None:
        """Return which number of a line passes the limit; None when none does."""
        numbers = enumerate(numbers_in(text))
        return next((at for at, number in numbers if passes(self.condition, number)), None)

    def _happened(self, finding: Finding, *, is_news: bool = False) -> Proven:
        """End a look at which what was asked for is true; what was true before was told before."""
        is_told = self.memory.is_true and not is_news
        return self._proven(finding.text, None if is_told else finding, is_true=True)

    def _keep(self, lines: list[int], number: int = 0) -> None:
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
        unit = currency_in(self.condition.unit)
        return any(
            number > 0
            and passes(self.condition, number)
            and (unit is None or currency_of(text, at) == unit)
            for at, number in enumerate(numbers_in(text)[:_NUMBERS_JUDGED])
        )


_Finds = list[tuple[WatchSpot, Found | None]]


def is_same_text(one: str, other: str) -> bool:
    return title_key(one) == title_key(other)
