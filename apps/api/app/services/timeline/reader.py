"""Reading a user's timeline: an overview, a filtered list, counts, or one entry with its whole chain.

One line per thing, newest first, the same thing repeated folded into one line, so an answer to
"what happened?" stays short however much did.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import json
import re

from pydantic import JsonValue

from app.constants.timeline import (
    TIMELINE_BATCH,
    TIMELINE_LINES,
    TIMELINE_LOOKBACK,
    TIMELINE_READ_LIMIT,
    TIMELINE_RETENTION,
    TIMELINE_STUCK_AFTER,
    TROUBLE_LINES,
    TROUBLE_LOOKBACK,
    Kind,
    Result,
    Why,
)
from app.db.repositories.timeline_entries import (
    TimelineCount,
    TimelineFilter,
    UsualGap,
    timeline_entries_repository,
)
from app.memory.user_time import resolve_user_timezone
from app.models.timeline_models import TimelineEntry
from app.services.timeline.failure import without_secrets
from app.utils.timezone import Timezone

_AGO = re.compile(r"^(\d{1,4})\s*(m|h|d|w)$")
_UNITS = {"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}
#: How far back a chain is followed before it is taken for a loop.
_CHAIN_DEPTH = 12
_CHAIN_CHILDREN = 15
#: A thing has gone quiet once it has not worked for this many of its own usual gaps.
_QUIET_GAPS = 3
_LATE_AFTER = timedelta(minutes=5)


class UnreadableTimeError(ValueError):
    """The caller named a time nothing here can read."""


def since_when(asked: str | None, zone: Timezone, now: datetime) -> datetime:
    """Read "2h", "3d" or a local date or time as a moment, never older than what is kept."""
    oldest = now - TIMELINE_RETENTION
    if not asked:
        return now - TIMELINE_LOOKBACK
    if ago := _AGO.match(asked.strip().lower()):
        moment = now - timedelta(**{_UNITS[ago.group(2)]: int(ago.group(1))})
        return max(moment, oldest)
    try:
        moment = datetime.fromisoformat(asked.strip())
    except ValueError as error:
        raise UnreadableTimeError(
            f"since={asked!r} is neither how long ago (2h, 3d, 1w) nor a date (2026-12-20, 2026-12-20T09:00)"
        ) from error
    return max(moment if moment.tzinfo else moment.replace(tzinfo=zone.tzinfo), oldest)


@dataclass(frozen=True)
class _Fold:
    """One line's worth of entries: the newest of a run of the same thing, and how many there were."""

    entry: TimelineEntry
    times: int
    #: How many different things the line stands for; more than one names none of them.
    things: int = 1


def _folded(entries: Iterable[TimelineEntry]) -> list[_Fold]:
    """Fold entries that would read the same into the newest of them, in order."""
    folds: dict[tuple[object, ...], _Fold] = {}
    for entry in entries:
        alike = (entry.what, entry.on_id, entry.result, entry.why, entry.details.get("message"))
        times = _repeats(entry)
        first = folds.get(alike)
        folds[alike] = (
            _Fold(entry, times) if first is None else _Fold(first.entry, first.times + times)
        )
    return _bulk_folded(list(folds.values()))


def _bulk_folded(folds: list[_Fold]) -> list[_Fold]:
    """Fold many things that met one fate from one cause (240 approvals answered at once) into one line."""
    batches: dict[tuple[object, ...], list[_Fold]] = {}
    for fold in folds:
        entry = fold.entry
        batch = (entry.what, entry.result, entry.why, entry.cause)
        batches.setdefault(batch if entry.cause else (entry.id,), []).append(fold)
    shown: list[_Fold] = []
    for alike in batches.values():
        if len(alike) < TIMELINE_BATCH:
            shown += alike
        else:
            shown.append(_Fold(alike[0].entry, sum(f.times for f in alike), things=len(alike)))
    place = {fold.entry.id: position for position, fold in enumerate(folds)}
    return sorted(shown, key=lambda fold: place[fold.entry.id])


def _repeats(entry: TimelineEntry) -> int:
    folded = entry.details.get("folded")
    return folded if isinstance(folded, int) else 1


def _clock(moment: datetime, zone: Timezone, now: datetime) -> str:
    local, today = moment.astimezone(zone.tzinfo), now.astimezone(zone.tzinfo).date()
    return local.strftime("%H:%M" if local.date() == today else "%b %d %H:%M")


def _span(length: timedelta) -> str:
    """Return a length of time as its two largest units would be said: 40s, 12m, 3h, 2d."""
    seconds = int(length.total_seconds())
    for size, unit in ((86400, "d"), (3600, "h"), (60, "m")):
        if seconds >= size:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


def _changes(details: dict[str, JsonValue]) -> str:
    """Say what a plain change changed: each value before and after, then what else was touched."""
    parts: list[str] = []
    values = details.get("values")
    if isinstance(values, dict):
        for name, moved in values.items():
            if not isinstance(moved, dict):
                continue
            was, now = moved.get("from"), moved.get("to")
            if was is None:
                parts.append(f"{name}={_short(now)}")
            else:
                parts.append(
                    f"{name} {_short(was)} -> {_short(now) if now is not None else 'none'}"
                )
    changed = details.get("changed")
    if isinstance(changed, list):
        parts.append(f"{', '.join(str(name) for name in changed)} edited")
    return "; ".join(parts)


def _short(value: JsonValue) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 60 else text[:57] + "..."


def line(
    entry: TimelineEntry, zone: Timezone, now: datetime, *, times: int = 1, things: int = 1
) -> str:
    """Write one entry as one line: its id, when, what, on what, how it ended, why, and what explains it."""
    name = f' "{_short(entry.on_name)}"' if entry.on_name else ""
    ended = entry.result.value.upper() if entry.result is not Result.DONE else "done"
    why = f" {entry.why.value}" if entry.why else ""
    facts: list[str] = []
    code, message = entry.details.get("code"), entry.details.get("message")
    if message or code:
        facts.append(": ".join(without_secrets(str(part)) for part in (code, message) if part))
    if said := _changes(entry.details):
        facts.append(said)
    if entry.due_at is not None and entry.result is Result.MISSED:
        facts.append(f"was due {_clock(entry.due_at, zone, now)}")
    elif entry.due_at is not None and entry.at - entry.due_at > _LATE_AFTER:
        facts.append(f"{_span(entry.at - entry.due_at)} late")
    if entry.result is Result.OPEN:
        facts.append(f"open for {_span(now - entry.at)}")
    if entry.tries > 1:
        facts.append(f"{entry.tries} tries")
    if things > 1:
        facts.append(f"{things} of these together, this is one")
    elif times > 1:
        facts.append(f"{times} times, this is the last")
    tail = f" ({'; '.join(facts)})" if facts else ""
    return f"e{entry.id} {_clock(entry.at, zone, now)} {entry.what}{name} {ended}{why} by {entry.who.value}{tail}"


async def listed(
    user_id: str, asked: TimelineFilter, zone: Timezone, *, limit: int = TIMELINE_LINES
) -> str:
    """List what the filter keeps, folded, newest first, and say what was left out."""
    now = datetime.now(UTC)
    entries = await timeline_entries_repository.list_asked(
        user_id, asked, limit=TIMELINE_READ_LIMIT
    )
    if not entries:
        return f"Nothing on record since {_clock(asked.since, zone, now)} for that."
    folds = _folded(entries)
    lines = [
        line(fold.entry, zone, now, times=fold.times, things=fold.things) for fold in folds[:limit]
    ]
    if len(folds) > limit:
        lines.append(
            f"(+{len(folds) - limit} more; narrow it with what, on, result or a later since)"
        )
    if len(entries) == TIMELINE_READ_LIMIT:
        lines.append(
            f"(only the newest {TIMELINE_READ_LIMIT} were read; count=true counts them all)"
        )
    return "\n".join(lines)


async def counted(user_id: str, asked: TimelineFilter, zone: Timezone) -> str:
    """Count what the filter keeps, by what it was, on what, and how it ended."""
    now = datetime.now(UTC)
    counts = await timeline_entries_repository.count_asked(user_id, asked)
    if not counts:
        return f"Nothing on record since {_clock(asked.since, zone, now)} for that."
    lines = [_count_line(count, zone, now) for count in counts[: TIMELINE_LINES * 2]]
    if len(counts) > len(lines):
        lines.append(f"(+{len(counts) - len(lines)} rarer kinds)")
    return "\n".join(lines)


def _count_line(count: TimelineCount, zone: Timezone, now: datetime) -> str:
    name = f' "{_short(count.on_name)}"' if count.on_name else ""
    why = f" {count.why.value}" if count.why else ""
    last = f"last e{count.last_id} {_clock(count.last_at, zone, now)}"
    return f"{count.count} x {count.what}{name} {count.result.value}{why} ({last})"


async def chain(user_id: str, entry_id: int, zone: Timezone) -> str:
    """Show one entry in full, with what led to it and what it led to."""
    now = datetime.now(UTC)
    entry = await timeline_entries_repository.get_entry(user_id, entry_id)
    if entry is None:
        return f"There is no e{entry_id} on this user's timeline."
    causes: list[TimelineEntry] = []
    seen, cause = {entry.key}, entry.cause
    while cause is not None and cause not in seen and len(causes) < _CHAIN_DEPTH:
        seen.add(cause)
        found = await timeline_entries_repository.get_by_key(user_id, cause)
        if found is None:
            break
        causes.append(found)
        cause = found.cause
    caused = await timeline_entries_repository.list_caused(
        user_id, entry.key, limit=TIMELINE_READ_LIMIT
    )
    folds = _folded(caused)
    lines = [f"because of {line(found, zone, now)}" for found in reversed(causes)]
    lines.append(f"> {line(entry, zone, now)}")
    if about := entry.details.get("about"):
        lines.append(f"  details: {json.dumps(about, ensure_ascii=False)}")
    if entry.on_id:
        lines.append(f"  id: {entry.on_id}")
    lines += [
        f"led to {line(fold.entry, zone, now, times=fold.times, things=fold.things)}"
        for fold in folds[:_CHAIN_CHILDREN]
    ]
    if len(folds) > _CHAIN_CHILDREN:
        lines.append(f"led to {len(folds) - _CHAIN_CHILDREN} more")
    if not caused and entry.result is not Result.OPEN:
        lines.append("led to nothing on record")
    return "\n".join(lines)


def _gone_quiet(gaps: Sequence[UsualGap], now: datetime) -> list[UsualGap]:
    return [
        gap
        for gap in gaps
        if now - gap.last_at > max(gap.usual_gap * _QUIET_GAPS, timedelta(hours=1))
    ]


async def overview(user_id: str, since: datetime, zone: Timezone) -> str:
    """Say how things stand: what went wrong, what waits, what went quiet, then how much worked."""
    now = datetime.now(UTC)
    problems = await timeline_entries_repository.list_problems(
        user_id, since, limit=TIMELINE_READ_LIMIT
    )
    waiting = await timeline_entries_repository.list_open(user_id, limit=TIMELINE_READ_LIMIT)
    gaps = await timeline_entries_repository.usual_gaps(user_id, now - TIMELINE_RETENTION)
    counts = await timeline_entries_repository.count_asked(user_id, TimelineFilter(since=since))
    sections = [f"Since {_clock(since, zone, now)}, times are {zone.value}."]

    folds = _folded(problems)
    if folds:
        sections.append(f"WENT WRONG ({sum(fold.times for fold in folds)}):")
        sections += [
            line(fold.entry, zone, now, times=fold.times, things=fold.things)
            for fold in folds[:TIMELINE_LINES]
        ]
        if len(folds) > TIMELINE_LINES:
            sections.append(f'(+{len(folds) - TIMELINE_LINES} more: result="problems")')
    else:
        sections.append("WENT WRONG: nothing on record.")

    asks = [entry for entry in waiting if entry.why is Why.AWAITING_ANSWER]
    stuck = [
        entry for entry in waiting if entry not in asks and now - entry.at > TIMELINE_STUCK_AFTER
    ]
    if asks:
        sections.append("WAITING ON THE USER:")
        sections += [line(entry, zone, now) for entry in asks[:TIMELINE_LINES]]
    if stuck:
        sections.append("STARTED AND NOT FINISHED:")
        sections += [line(entry, zone, now) for entry in stuck[:TIMELINE_LINES]]
    if quiet := _gone_quiet(gaps, now):
        sections.append("GONE QUIET (used to happen regularly):")
        sections += [
            f'{gap.what} "{gap.on_name or gap.on_id}" worked {gap.times} times, about every '
            f"{_span(gap.usual_gap)}; last {_clock(gap.last_at, zone, now)}"
            for gap in quiet[:TIMELINE_LINES]
        ]
    worked: dict[str, int] = {}
    for count in counts:
        if count.result in {Result.DONE, Result.NOTHING} and count.what in Kind:
            worked[count.what] = worked.get(count.what, 0) + count.count
    if worked:
        most_first = sorted(worked.items(), key=lambda item: -item[1])
        sections.append("WORKED: " + ", ".join(f"{what} {times}" for what, times in most_first))
    return "\n".join(sections)


def _already_dealt_with(entry: TimelineEntry) -> bool:
    """Whether a problem needs no word from GAIA: its own slip put right in the run, or a no the user saw on screen."""
    refused_on_screen = entry.what == Kind.REQUEST_MADE and entry.result is Result.REFUSED
    return entry.why is Why.BAD_INPUT or refused_on_screen


async def trouble(user_id: str) -> list[str]:
    """Return the newest things that went wrong and have not worked since, for GAIA to know before it answers."""
    now = datetime.now(UTC)
    problems = await timeline_entries_repository.list_problems(
        user_id, now - TROUBLE_LOOKBACK, limit=TIMELINE_READ_LIMIT
    )
    if not problems:
        return []
    zone = await resolve_user_timezone(user_id)
    told = [entry for entry in problems if not _already_dealt_with(entry)]
    return [
        line(fold.entry, zone, now, times=fold.times, things=fold.things)
        for fold in _folded(told)[:TROUBLE_LINES]
    ]
