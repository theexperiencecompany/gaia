"""Lay the fact pool out as the plain text the composition reads, one line per item that the voice reads too."""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime

from app.agents.prompts.brief_fact_prompts import (
    BACKLOG_STATE,
    CALENDAR_EMPTY_IN,
    CALENDAR_LISTED_IN,
    CALENDAR_UNAVAILABLE,
    DONE_BY,
    DOWN_ASK_NOTE,
    DOWN_NOTE,
    GOAL_WORK,
    GROUP_CHANGES,
    GROUP_LINE,
    GROUP_MORE,
    ITEM_STATES_LEGEND,
    LINKABLE,
    MOVED_SINCE,
    MUST_SHOW_MARK,
    NO_CALENDAR_CONNECTED,
    NOT_SHARED_NOTE,
    ON_ONE_SUBJECT,
    OPEN_STATE,
    POOL_PART_EMPTY,
    POOL_PARTS,
    RECENT_OPENINGS,
    REPEAT_MARK,
    SCOUT_STATE,
    SHOWN_NOT_TOTAL_SERIES,
    SIGNED_OUT_NOTE,
    TITLE_ONLY_LINE,
    UNLISTED_LINE,
    UNREAD_NOTE,
    WAITING_ON_YOU,
)
from app.constants.briefing import BRIEF_GROUP_LINES_CHARS, BRIEF_GROUP_TITLES_CHARS
from app.constants.integrations import ReadReason
from app.constants.scouts import SCOUT_DOWN_DAYS_BEFORE_ASK
from app.models.brief_candidate_models import BriefCandidate
from app.models.brief_item_models import ItemState
from app.models.brief_payload_models import UnreadSource
from app.models.brief_pool_models import DataSeries, GoalState, QuoteSpan, SeriesShape
from app.models.brief_slot_models import FactField, FactSlot
from app.models.scout_models import SignalImportance
from app.services.briefing.artifacts import ArtifactFact
from app.services.briefing.calendar_read import CalendarGap
from app.services.briefing.clock import UserClock, due_on
from app.services.briefing.fact_pool.groups import news_groups, pool_groups
from app.services.briefing.fact_pool.pool import FactPool, PoolContext
from app.services.briefing.formats import dated, day, moment
from app.services.briefing.scouts.facts import people_note, seen_note
from app.services.briefing.slots import BriefFact, figure, series_figures
from app.utils.timezone import Timezone


def since_note(opens: datetime, clock: UserClock) -> str:
    """Say when the brief's done window opens, on the user's clock: "Sat Nov 14, 8:00 AM"."""
    return moment(opens.astimezone(clock.tz))


def _day(iso: str, today: date) -> str:
    on = date.fromisoformat(iso)
    return f"{day(on)} (today)" if on == today else day(on)


@dataclass(frozen=True)
class Voiced:
    """What an item's line says to the voice instead of what the composition reads.

    The brief's own title for it, the slots that write its time and count, whether it has
    something to link, and the deliverable GAIA's finished or open work holds. Whether GAIA
    can act on it is the composition's alone: code writes the lead's offer.
    """

    fact: BriefFact
    linkable: bool = False
    artifact: ArtifactFact | None = None


def item_state(item: BriefCandidate, voiced: Voiced | None = None) -> str:
    """Say how an item stands: a calendar event, backlog on their list, or its kind's state.

    A scout row reads as found by its scout until the composition places it; the voice reads it
    as placed.
    """
    if item.is_event:
        return "calendar event"
    if item.backlog:
        return BACKLOG_STATE
    if item.state is ItemState.LOOKBACK and item.todo_id is not None:
        return DONE_BY[item.finished_by]
    if item.standing is not None:
        return OPEN_STATE
    if item.signal is not None:
        placed = voiced.fact.kind if voiced is not None else None
        return SCOUT_STATE if placed is None else placed.label.lower()
    return item.state.label.lower()


def repeat_note(item: BriefCandidate, clock: UserClock) -> str | None:
    """Say that an earlier brief already showed an item as it stands; None when it is news."""
    if not item.is_repeat or item.memory is None:
        return None
    return f"{REPEAT_MARK} ({seen_note(item.memory, clock)})"


def count_part(count: int, slot: FactSlot | None = None) -> str | None:
    """Say how many tracked todos one item stands for, by the slot that writes it when there is one."""
    if count <= 1:
        return None
    return f"{count if slot is None else f'{slot} ({count})'} {ON_ONE_SUBJECT}"


def stands_part(
    item_id: int, item: BriefCandidate, clock: UserClock, voiced: Voiced | None = None
) -> str | None:
    """Say where open tracked work stands, and the day GAIA is back on it; None when GAIA is simply on it.

    To the voice, the item's time slot writes that day when the item has no other time.
    """
    if item.standing is None:
        return None
    if item.back_at is None:
        return f"stands: {item.standing}"
    back = due_on(item.back_at, clock)
    if voiced is not None and item.time is None and item.due_at is None:
        back = f"{FactSlot(item_id, FactField.TIME)} ({back})"
    return f"stands: {item.standing} {back}"


def item_line(
    item_id: int, item: BriefCandidate, clock: UserClock, voiced: Voiced | None = None
) -> str:
    """Say one item with every fact its producer knows: its app, state, title and the rest.

    The composition and the voice read the same line; the voice's names its slots beside
    the time and count they write, and what its deliverable holds, but not whether GAIA acts.
    """
    parts = [
        f"{_head(item_id, item, voiced)}: {item.title if voiced is None else voiced.fact.title}"
    ]
    if (stands := stands_part(item_id, item, clock, voiced)) is not None:
        parts.append(stands)
    if item.detail:
        parts.append(item.detail)
    parts += item.changes
    parts += _when(item_id, item, clock, voiced)
    if item.people:
        signal = item.signal
        role = signal.people_role if signal is not None and item.people == signal.people else None
        parts.append(people_note(item.people, role, signal.people_you if signal else ()))
    parts += _what_it_asks(item_id, item, voiced)
    if item.also_in:
        parts.append(f"also found by {', '.join(item.also_in)}")
    if (repeat := repeat_note(item, clock)) is not None:
        parts.append(repeat)
    if (moved := moved_note(item)) is not None:
        parts.append(moved)
    if item.must_show is not None and voiced is None:
        parts.append(MUST_SHOW_MARK.format(reason=item.must_show.value))
    if voiced is not None and (art := voiced.artifact) is not None:
        parts += _deliverable(art)
    return " | ".join(parts)


def _head(item_id: int, item: BriefCandidate, voiced: Voiced | None = None) -> str:
    head = f"{item_id}. [{item.app}] {item_state(item, voiced)}"
    return f"{head}, important" if item.importance is SignalImportance.HIGH else head


def _when(item_id: int, item: BriefCandidate, clock: UserClock, voiced: Voiced | None) -> list[str]:
    """Say when an item happens or is due; to the voice, by the slot that writes it."""
    due = due_on(item.due_at, clock) if item.due_at is not None else None
    meaning = item.signal.due_label if item.signal is not None else None
    means = f" ({meaning})" if meaning else ""
    if voiced is not None:
        slot = FactSlot(item_id, FactField.TIME)
        said = voiced.fact.time
        if said is None or (item.time is None and item.due_at is None):
            return []
        return [f"at {slot} ({said})" if item.time is not None else f"due {slot} ({said}){means}"]
    return [
        *([f"at {item.time}"] if item.time is not None else []),
        *([f"due {due}{means}"] if due is not None else []),
    ]


def _what_it_asks(item_id: int, item: BriefCandidate, voiced: Voiced | None) -> list[str]:
    """Say its count, ask or result, whether it opens, and to the composition whether GAIA acts."""
    slot = FactSlot(item_id, FactField.COUNT) if voiced is not None else None
    parts = [counted] if (counted := count_part(item.count, slot)) is not None else []
    if item.action is not None:
        parts.append(f"action {item.action.value}")
    if item.outcome is not None:
        parts.append(f"outcome {item.outcome.value}")
    if voiced is not None:
        parts += [GOAL_WORK] if voiced.fact.goal_work else []
        return [*parts, LINKABLE] if voiced.linkable else parts
    if item.url or item.todo_id:
        parts.append(LINKABLE)
    parts.append(
        "GAIA can act on it" if item.gaia_acts else f"GAIA can only read {item.app}: no offer on it"
    )
    return parts


def _deliverable(art: ArtifactFact) -> list[str]:
    """Say what GAIA's work holds: its result in brief, its size, and whether it waits on the user."""
    parts = [f"summary: {art.snippet}"] if art.snippet else []
    parts.append(f"artifact holds ~{art.chars} chars")
    if art.action:
        parts.append(WAITING_ON_YOU)
    return parts


def series_line(series: DataSeries, today: date) -> str:
    """Say a series' every point and the figures its slots render."""
    if series.shape is SeriesShape.TIME_SERIES:
        laid = "per day: " + " · ".join(f"{_day(p.x, today)} {figure(p.y)}" for p in series.points)
    else:
        laid = "by category: " + " · ".join(f"{p.x} {figure(p.y)}" for p in series.points)
    figures = ", ".join(f"{f.value} {text}" for f, text in series_figures(series).items())
    unit = f", in {series.unit}" if series.unit else ""
    line = (
        f"{series.id} | {series.label}{unit} ({series.app}), {series.shape.value} "
        f"of {len(series.points)} points | {laid} | figures: {figures}"
    )
    return f"{line} | {SHOWN_NOT_TOTAL_SERIES}" if series.shown_not_total else line


def quote_line(quote: QuoteSpan) -> str:
    return f'{quote.id} | {quote.author}, in {quote.app}, on item {quote.item_id}: "{quote.text}"'


def goal_progress(goal: GoalState) -> str:
    """Say what moved on a goal and over which days: who finished its work, and how much is open."""
    since = f" since {day(date.fromisoformat(goal.since))}" if goal.since else ""
    others = goal.done - goal.done_by_gaia - goal.done_by_you
    owners = [
        f"{n} by {who}"
        for n, who in (
            (goal.done_by_gaia, "GAIA"),
            (goal.done_by_you, "the user"),
            (others, "an event, or no one recorded"),
        )
        if n
    ]
    finished = f"{goal.done} finished{since}" + (f" ({', '.join(owners)})" if owners else "")
    return f"{finished}, {goal.open} open"


def goal_line(goal: GoalState) -> str:
    line = f'{goal.id} | "{goal.statement}"'
    if not goal.linked:
        return f"{line} | no todo names what it is about"
    line = f"{line} | linked todos: {goal_progress(goal)}: " + "; ".join(goal.linked)
    return f"{line} | stuck a week or more: {'; '.join(goal.stalled)}" if goal.stalled else line


@dataclass(frozen=True)
class _Laid:
    """The items laid out in their groups' shares: the lines, and the ids each group listed."""

    lines: list[str]
    listed: dict[str, list[int]]
    #: The items laid out whole: only their quotes go with them, so a flooded group stays in its share.
    whole: frozenset[int]


def _title_line(item_id: int, item: BriefCandidate, clock: UserClock) -> str:
    """Say an item by its head and title, with how it changed and still marked as a repeat when one."""
    parts = [TITLE_ONLY_LINE.format(head=_head(item_id, item), title=item.title), *item.changes]
    if (repeat := repeat_note(item, clock)) is not None:
        parts.append(repeat)
    return " | ".join(parts)


def _laid_out(pool: FactPool, ids: Iterable[int]) -> _Laid:
    """Lay out the items, each group in a bounded share of the prompt, never one it must show.

    A group's items get their whole line while BRIEF_GROUP_LINES_CHARS lasts, then their title
    while BRIEF_GROUP_TITLES_CHARS lasts; the rest are counted for its note to sum up.
    """
    clock = pool.context.clock
    group_of = {i: group for group, members in pool_groups(pool).items() for i in members}
    whole: Counter[str] = Counter()
    titled: Counter[str] = Counter()
    unlisted: Counter[str] = Counter()
    listed: dict[str, list[int]] = {}
    lines: list[str] = []
    in_full: set[int] = set()
    for item_id in ids:
        item = pool.items[item_id]
        line = item_line(item_id, item, clock)
        group = group_of.get(item_id)
        if group is not None and not item.must_show:
            if whole[group] + len(line) <= BRIEF_GROUP_LINES_CHARS:
                whole[group] += len(line)
                in_full.add(item_id)
            elif (
                titled[group] + len(short := _title_line(item_id, item, clock))
                <= BRIEF_GROUP_TITLES_CHARS
            ):
                titled[group] += len(short)
                line = short
            else:
                unlisted[group] += 1
                continue
        else:
            in_full.add(item_id)
        lines.append(line)
        if group is not None:
            listed.setdefault(group, []).append(item_id)
    lines += [UNLISTED_LINE.format(count=n, group=group) for group, n in unlisted.items()]
    return _Laid(lines, listed, frozenset(in_full))


def item_lines(pool: FactPool, ids: Iterable[int] | None = None) -> list[str]:
    """Lay out the items (every item by default), each group within its share of the prompt."""
    return _laid_out(pool, pool.items if ids is None else ids).lines


def group_lines(pool: FactPool) -> list[str]:
    """Say each group: its id, its app, the items listed and how many more, and how many are news."""
    news = news_groups(pool)
    listed = _laid_out(pool, pool.items).listed
    lines: list[str] = []
    for group, ids in pool_groups(pool).items():
        fresh = news.get(group, [])
        shown = listed.get(group, [])
        members = ", ".join(map(str, shown))
        if len(shown) < len(ids):
            members = GROUP_MORE.format(ids=members, count=len(ids) - len(shown))
        line = GROUP_LINE.format(
            group=group, app=pool.items[ids[0]].app, ids=members, news=len(fresh)
        )
        moved = sum(pool.items[i].moved for i in fresh)
        gone = sum(pool.items[i].gone for i in fresh)
        counts = GROUP_CHANGES.format(new=len(fresh) - moved - gone, moved=moved, gone=gone)
        lines.append(line + counts if fresh else line)
    return lines


def moved_note(item: BriefCandidate) -> str | None:
    """Say where an item of GAIA's own stood at the last brief when it moved since; a scout row says it in its detail."""
    memory = item.memory
    if item.signal is not None or not item.moved or memory is None or memory.last_state is None:
        return None
    return MOVED_SINCE.format(was=ItemState(memory.last_state).label.lower())


def pool_block(pool: FactPool) -> str:
    """Lay out every item, series, quote and goal by id; a part with nothing in it says so."""
    clock = pool.context.clock
    today = clock.now_local.date()
    legend = ITEM_STATES_LEGEND.format(done_since=since_note(pool.context.done_since, clock))
    items, groups, series, quotes, goals = POOL_PARTS
    laid = _laid_out(pool, pool.items)
    parts = [
        f"{items} ({legend})",
        "\n".join(laid.lines) or POOL_PART_EMPTY,
        groups,
        "\n".join(group_lines(pool)) or POOL_PART_EMPTY,
        series,
        "\n".join(series_line(s, today) for s in pool.series) or POOL_PART_EMPTY,
        quotes,
        "\n".join(quote_line(q) for q in pool.quotes if q.item_id in laid.whole) or POOL_PART_EMPTY,
        goals,
        "\n".join(goal_line(g) for g in pool.goals) or POOL_PART_EMPTY,
    ]
    return "\n".join(parts)


def _calendar_line(context: PoolContext) -> str:
    if context.calendar is CalendarGap.NOT_CONNECTED:
        return NO_CALENDAR_CONNECTED
    if context.calendar is CalendarGap.UNAVAILABLE:
        return CALENDAR_UNAVAILABLE
    if not context.calendar:
        return CALENDAR_EMPTY_IN.format(span=context.calendar_span)
    return CALENDAR_LISTED_IN.format(span=context.calendar_span, count=context.calendar)


#: What the brief is told of each reason an app went unread, beyond its name.
_REASON_NOTES = {
    ReadReason.SIGNED_OUT: SIGNED_OUT_NOTE,
    ReadReason.NOT_SHARED: NOT_SHARED_NOTE,
    ReadReason.DOWN: DOWN_NOTE,
}


def unread_note(unread: list[UnreadSource]) -> str | None:
    """Say which connected apps went unread, and which of them need a reconnect; None when all were read."""
    if not unread:
        return None
    note = UNREAD_NOTE.format(apps=", ".join(dict.fromkeys(source.app for source in unread)))
    for reason, said in _REASON_NOTES.items():
        apps = [s.app for s in unread if s.reason is reason]
        if apps:
            note += said.format(apps=", ".join(dict.fromkeys(apps)))
    for source in unread:
        if source.reason is ReadReason.DOWN and source.down_days == SCOUT_DOWN_DAYS_BEFORE_ASK:
            note += DOWN_ASK_NOTE.format(app=source.app, days=source.down_days)
    return note


def context_block(context: PoolContext) -> str:
    """Say the day the pool sits in: the date, the calendar's load and how recent briefs opened."""
    lines = [
        f"{dated(context.clock.today)}, {Timezone.parse(context.clock.tz)}.",
        _calendar_line(context),
    ]
    if (unread := unread_note(context.unread)) is not None:
        lines.append(unread)
    if context.recent_openings:
        openings = "; ".join(f'"{line}"' for line in context.recent_openings)
        lines.append(RECENT_OPENINGS.format(openings=openings))
    return "\n".join(lines)
