"""The questions a watch puts to the small model: rare, about a few lines, and each answer checkable by code."""

from collections.abc import Iterable, Sequence
from datetime import datetime
from string import ascii_uppercase
from typing import Annotated, Final, Literal, TypeVar

from pydantic import AwareDatetime, BaseModel

from app.agents.llm.client import StructuredCallOptions, ainvoke_structured, metered_config
from app.agents.prompts.watch_prompts import (
    WATCH_COUNT_PROMPT,
    WATCH_LIST_PROMPT,
    WATCH_LOOK_PROMPT,
    WATCH_NEWS_PROMPT,
    WATCH_PAGE_FOUND,
    WATCH_PAGE_NAMED,
    WATCH_PLAN_PROMPT,
    WATCH_SETUP_PROMPT,
)
from app.models.field_types import LEFT_OUT_IF_BLANK
from app.models.task_models import TaskWatch
from app.models.watch_models import WatchPick
from app.services.hil.utils import untrusted_fence
from app.services.tasks.watching.lists import Entry, EntryList, lists_on
from app.services.tasks.watching.page import Page
from app.services.tasks.watching.relevant import lines_worth_showing

_Answer = TypeVar("_Answer", bound=BaseModel)
_HELD: Final = StructuredCallOptions(schema_held=True)
_LISTS_SHOWN: Final = 8
_ENTRIES_SHOWN: Final = 3
_HEADING_SHOWN_CHARS: Final = 50
_TITLE_SHOWN_CHARS: Final = 80
_NO_TITLE: Final = "(no title)"
_SETUP_CHARS: Final = 9000
_LOOK_CHARS: Final = 6000
_LIST_CHARS: Final = 3500
#: Entries are numbered from here, so a rank written on the page is never taken for a number of ours.
_ENTRY_NUMBERS_FROM: Final = 101
_IN_NO_ROW: Final = -1
#: How far apart the lines of one row can be.
_ROW_WITHIN: Final = 8
#: How much of what stands beside each entry is shown, shared out among them.
_BESIDE_CHARS: Final = 7000
_BESIDE_EACH: Final = range(160, 701)
#: The most entries, and the most new lines, one question holds.
ENTRIES_ASKED: Final = 60
NEWS_ASKED: Final = 40


#: Parts of an answer a model has no use for come back blank as often as left out.
_MaybeText = Annotated[str | None, LEFT_OUT_IF_BLANK]
_MaybeTime = Annotated[AwareDatetime | None, LEFT_OUT_IF_BLANK]


class Plan(BaseModel):
    """Where a sentence without a page may be seen."""

    urls: list[str]
    search: str
    is_everywhere: bool
    needs_sign_in: bool
    reply_from: _MaybeText
    reply_by: _MaybeTime
    question: _MaybeText


class SetUp(BaseModel):
    """What on a page to watch, and what makes it happen."""

    kind: Literal["number", "state", "list", "uptime", "elsewhere"]
    label: str
    lines: list[int]
    which_list: _MaybeText
    value: _MaybeText
    direction: Annotated[Literal["below", "above"] | None, LEFT_OUT_IF_BLANK]
    limit: Annotated[float | None, LEFT_OUT_IF_BLANK]
    counts: _MaybeText
    every_change: bool
    states: list[str]
    final_states: list[str]
    is_true_now: bool
    shows_new: bool
    by: _MaybeTime
    every_minutes: int
    question: _MaybeText


class Sight(BaseModel):
    """What the model saw where code was in doubt."""

    page_is_about: str
    same_thing: bool
    lines: list[int]
    value: _MaybeText
    happened: Literal["yes", "mixed", "no", "cannot_tell"]
    is_over: bool
    why: str


class ListSight(BaseModel):
    """Where a list went."""

    page_is_about: str
    same_thing: bool
    which_list: _MaybeText
    empty_line: Annotated[int | None, LEFT_OUT_IF_BLANK]
    why: str


class Counted(BaseModel):
    """Which new entries are what was asked about."""

    counts: list[int]
    maybe: list[int]


class News(BaseModel):
    """Whether lines new elsewhere on a page say it happened."""

    line: Annotated[int | None, LEFT_OUT_IF_BLANK]
    happened: bool
    why: str


async def plan_for(user_id: str, sentence: str, now: datetime) -> Plan:
    """Ask where a sentence could be seen."""
    prompt = WATCH_PLAN_PROMPT.format(now=_said(now), sentence=sentence)
    return await _ask(user_id, Plan, prompt, "task_watch_plan")


async def what_to_watch(
    user_id: str, sentence: str, page: Page, now: datetime, *, is_named: bool
) -> SetUp:
    """Ask what on a page to watch for a sentence; is_named when the user gave the page."""
    shown = lines_worth_showing(page, sentence, limit=_SETUP_CHARS)
    prompt = WATCH_SETUP_PROMPT.format(
        now=_said(now),
        sentence=sentence,
        title=page.title,
        url=page.url,
        whose=WATCH_PAGE_NAMED if is_named else WATCH_PAGE_FOUND,
        fence=untrusted_fence(),
        lines=_numbered(page, shown),
        lists=_lettered(lists_on(page)),
    )
    return await _ask(user_id, SetUp, prompt, "task_watch_setup")


async def look_again(
    user_id: str, watch: TaskWatch, pick: WatchPick, page: Page, *, doubt: str, about: Sequence[int]
) -> Sight:
    """Have the model read a value where code is in doubt; about names lines it must be shown."""
    shown = lines_worth_showing(
        page, watch.sentence, watch.source.label, limit=_LOOK_CHARS, always=about
    )
    counts = watch.condition.target
    prompt = WATCH_LOOK_PROMPT.format(
        sentence=watch.sentence,
        label=watch.source.label,
        then=repr(pick.title or _NO_TITLE),
        was=repr(pick.spots[0].text) if pick.spots else "nothing",
        doubt=doubt,
        fence=untrusted_fence(),
        title=page.title or _NO_TITLE,
        url=page.url,
        lines=_numbered(page, shown),
        counts=f" ({counts})" if counts else "",
    )
    return await _ask(user_id, Sight, prompt, "task_watch_look")


async def find_the_list(user_id: str, watch: TaskWatch, pick: WatchPick, page: Page) -> ListSight:
    """Have the model find a watched list none of whose entries are left."""
    shown = lines_worth_showing(page, watch.sentence, watch.source.label, limit=_LIST_CHARS)
    prompt = WATCH_LIST_PROMPT.format(
        sentence=watch.sentence,
        label=watch.source.label,
        then=repr(pick.title or _NO_TITLE),
        fence=untrusted_fence(),
        title=page.title or _NO_TITLE,
        url=page.url,
        lines=_numbered(page, shown),
        lists=_lettered(lists_on(page)),
    )
    return await _ask(user_id, ListSight, prompt, "task_watch_list")


async def which_count(
    user_id: str, watch: TaskWatch, entries: Sequence[Entry]
) -> tuple[list[Entry], list[Entry]]:
    """Return the entries that are what was asked about, and those that may be.

    An answer that names entries never shown is asked for once more; after that they all may be,
    since nonsense must not read as silence.
    """
    each = max(_BESIDE_EACH.start, min(_BESIDE_EACH.stop - 1, _BESIDE_CHARS // len(entries)))
    numbered = {_ENTRY_NUMBERS_FROM + at: entry for at, entry in enumerate(entries)}
    prompt = WATCH_COUNT_PROMPT.format(
        sentence=watch.sentence,
        counts=watch.condition.counts,
        fence=untrusted_fence(),
        lines="\n".join(
            f"{number}: {entry.title}" + (f" ({entry.detail[:each]})" if entry.detail else "")
            for number, entry in numbered.items()
        ),
    )
    for asked in (prompt, f"{prompt}\nUse only the numbers written before the entries."):
        said = await _ask(user_id, Counted, asked, "task_watch_count")
        if numbered.keys() >= {*said.counts, *said.maybe}:
            sure = [numbered[number] for number in dict.fromkeys(said.counts)]
            may_be = [numbered[n] for n in dict.fromkeys(said.maybe) if n not in said.counts]
            return sure, may_be
    return [], list(entries)


async def is_it_news(
    user_id: str, watch: TaskWatch, page: Page, reads: str, lines: Sequence[int]
) -> News:
    """Ask whether lines new elsewhere on a page say it happened."""
    prompt = WATCH_NEWS_PROMPT.format(
        sentence=watch.sentence,
        label=watch.source.label,
        title=page.title,
        value=repr(reads),
        fence=untrusted_fence(),
        lines="\n".join(_new_line(page, at) for at in lines[:NEWS_ASKED]),
    )
    return await _ask(user_id, News, prompt, "task_watch_news")


async def _ask(user_id: str, schema: type[_Answer], prompt: str, label: str) -> _Answer:
    return await ainvoke_structured(
        schema, prompt, label=label, config=metered_config(user_id), options=_HELD
    )


def _said(now: datetime) -> str:
    return now.isoformat(timespec="minutes")


def _new_line(page: Page, at: int) -> str:
    """Write a line with what it is about: the heading over it and what stands in its row."""
    line = page.lines[at]
    under = f'under "{line.heading[:_HEADING_SHOWN_CHARS]}": ' if line.heading else ""
    around = page.lines[max(0, at - _ROW_WITHIN) : at + _ROW_WITHIN + 1]
    row = [
        other.text[:_TITLE_SHOWN_CHARS]
        for other in around
        if line.row >= 0 and other.row == line.row
    ]
    beside = f" (its row: {' | '.join(row)})" if len(row) > 1 else ""
    return f"{at}: {under}{line.text}{beside}"


def _numbered(page: Page, shown: Iterable[int]) -> str:
    """Write lines with their numbers, those of one row together."""
    written: list[str] = []
    row = _IN_NO_ROW  # pragma: no mutate — the first line joins none either way
    for at in shown:
        line = page.lines[at]
        field = f"data {line.path.split(':', 1)[1]} = " if line.is_data else ""
        said = f"{at}: {field}{line.text}"
        if line.row == row != _IN_NO_ROW:
            written[-1] += f" | {said}"
        else:
            written.append(said)
        row = line.row
    return "\n".join(written)


def _by_letter(lists: Sequence[EntryList]) -> dict[str, EntryList]:
    """Return the lists that are shown, each under its letter."""
    shown = lists[:_LISTS_SHOWN]
    return dict(zip(ascii_uppercase, shown, strict=False))  # pragma: no mutate — the default


def _lettered(lists: Sequence[EntryList]) -> str:
    """Write each list with its letter and its first entries."""
    written = []
    for letter, each in _by_letter(lists).items():
        titles = [repr(entry.title[:_TITLE_SHOWN_CHARS]) for entry in each.entries[:_ENTRIES_SHOWN]]
        written.append(f"{letter} ({len(each.entries)} entries): {'; '.join(titles)}")
    return "\n".join(written) or "(none)"


def list_named(letter: str | None, lists: Sequence[EntryList]) -> EntryList | None:
    """Return the list an answer names by its letter; None when it names none that was shown."""
    return _by_letter(lists).get(letter[0].upper()) if letter else None
