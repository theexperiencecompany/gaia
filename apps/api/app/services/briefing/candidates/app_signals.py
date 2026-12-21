"""App signals as candidates: what the scouts found in the user's connected apps."""

from collections.abc import Mapping, Sequence
from datetime import timedelta
import math

from app.agents.prompts.brief_fact_prompts import (
    AMOUNT_CHANGED,
    DUE_CLEARED,
    DUE_MOVED,
    NOBODY,
    QUESTION_NOTES,
    REASSIGNED,
    RETITLED,
)
from app.constants.briefing import APP_ROW_NEWS_DAYS
from app.models.brief_candidate_models import BriefCandidate, CandidateOrigin, OutsideRef
from app.models.brief_item_models import ItemState
from app.models.scout_models import RememberedSignal, SignalImportance, assignees_of
from app.services.briefing.clock import UserClock, due_on
from app.services.briefing.scouts.facts import memory_note
from app.utils.timezone import as_utc


def _detail(item: RememberedSignal, clock: UserClock) -> str:
    signal = item.signal
    parts = [signal.kind]
    if signal.question is not None:
        parts.append(QUESTION_NOTES[signal.question.value])
    if signal.state:
        parts.append(f"{signal.app} shows it as {signal.state}")
    if signal.why:
        parts.append(f"why: {signal.why}")
    if signal.figures:
        parts.append(figures_note(signal.figures))
    parts.append(memory_note(item, clock))
    return " | ".join(parts)


def figures_note(figures: Mapping[str, float]) -> str:
    """Say an item's figures as label and value: "figures: credits left 480, errors 3"."""
    said = ", ".join(f"{label.replace('_', ' ')} {value:g}" for label, value in figures.items())
    return f"figures: {said}"


def change_notes(item: RememberedSignal, clock: UserClock) -> list[str]:
    """Say how the row's due date, title, assignees and amount changed since the last brief."""
    was, signal = item.previous, item.signal
    if was is None:
        return []
    notes: list[str] = []
    if was.due_at is not None:
        before = due_on(was.due_at, clock)
        notes.append(
            DUE_MOVED.format(was=before, now=due_on(signal.due_at, clock))
            if signal.due_at is not None
            else DUE_CLEARED.format(was=before)
        )
    if was.title is not None:
        notes.append(RETITLED.format(was=was.title))
    if was.assignees is not None:
        now = ", ".join(assignees_of(signal)) or NOBODY
        notes.append(REASSIGNED.format(was=", ".join(was.assignees) or NOBODY, now=now))
    if was.amount is not None:
        unit = f" {signal.amount_unit}" if signal.amount_unit else ""
        now = f"{signal.amount:g}{unit}" if signal.amount is not None else NOBODY
        notes.append(AMOUNT_CHANGED.format(was=f"{was.amount:g}{unit}", now=now))
    return notes


def _rank(item: RememberedSignal) -> tuple[bool, float]:
    """Order signals by the scout's urgency, then by how recently the app saw them move, undated last."""
    return (item.signal.importance is not SignalImportance.HIGH, -_touched(item))


def app_signal_candidates(
    remembered: Sequence[RememberedSignal], clock: UserClock
) -> list[BriefCandidate]:
    """Return one candidate per signal, important then most recently moved first."""
    return [
        BriefCandidate(
            origin=CandidateOrigin.APP_SIGNAL,
            source=item.signal.integration_id,
            app=item.signal.app,
            state=ItemState.YOU,
            title=item.signal.title,
            detail=_detail(item, clock),
            changes=change_notes(item, clock),
            people=list(item.signal.people),
            due_at=item.signal.due_at,
            url=item.signal.url,
            importance=item.signal.importance,
            signal=item.signal,
            ref=OutsideRef(
                integration_id=item.signal.integration_id,
                external_id=item.signal.external_id,
            ),
            memory=item.memory,
            moved=item.previous_state is not None or item.previous is not None,
            seen_before=item.baseline or _stale(item, clock),
        )
        for item in sorted(_newest_per_thread(remembered), key=_rank)
    ]


def _stale(item: RememberedSignal, clock: UserClock) -> bool:
    """Whether an unmoved row is past its news: its app last touched it APP_ROW_NEWS_DAYS ago or more.

    A row its app gives no date carries its news from when GAIA first read it.
    """
    if item.previous_state is not None or item.previous is not None:
        return False
    touched = as_utc(item.signal.updated_at or item.signal.created_at)
    if touched is None and item.memory is not None:
        touched = as_utc(item.memory.first_seen)
    return touched is not None and clock.now_local - touched >= timedelta(days=APP_ROW_NEWS_DAYS)


def _touched(item: RememberedSignal) -> float:
    moment = as_utc(item.signal.updated_at or item.signal.created_at)
    return moment.timestamp() if moment is not None else -math.inf


def _newest_per_thread(remembered: Sequence[RememberedSignal]) -> list[RememberedSignal]:
    """Keep only the newest row of each thread: an older message in it is superseded by the newer one."""
    newest: dict[tuple[str, str], RememberedSignal] = {}
    for item in remembered:
        thread = item.signal.thread
        if thread is None:
            continue
        key = (item.signal.integration_id, thread)
        if key not in newest or _touched(item) > _touched(newest[key]):
            newest[key] = item
    kept = set(map(id, newest.values()))
    return [item for item in remembered if item.signal.thread is None or id(item) in kept]
