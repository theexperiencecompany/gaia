"""App signals as candidates: what the scouts found in the user's connected apps."""

from collections.abc import Mapping, Sequence
import math
from typing import cast

from app.agents.prompts.brief_fact_prompts import (
    AMOUNT_CHANGED,
    DUE_CLEARED,
    DUE_MOVED,
    NOBODY,
    QUESTION_NOTES,
    REASSIGNED,
    RETITLED,
)
from app.constants.briefing import HEALTHY_STATE, TITLE_WORD, URGENT_STATE
from app.models.brief_candidate_models import BriefCandidate, CandidateOrigin, OutsideRef
from app.models.brief_item_models import ItemState
from app.models.scout_models import (
    LearnQuestion,
    RememberedSignal,
    Signal,
    SignalImportance,
    assignees_of,
)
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


#: The order records rank in by the question their call answers: what needs the user first.
_QUESTION_ORDER = (
    LearnQuestion.NEEDS_ME,
    LearnQuestion.BROKEN,
    LearnQuestion.COMING_UP,
    LearnQuestion.CHANGED,
    LearnQuestion.NUMBERS,
)


def _mentions_a_goal(signal: Signal, goal_terms: Sequence[str]) -> bool:
    said = [signal.title, signal.kind, *([signal.text] if signal.text else [])]
    return any(term.casefold() in part.casefold() for term in goal_terms if term for part in said)


def _rank(
    item: RememberedSignal, goal_terms: Sequence[str]
) -> tuple[bool, int, bool, float, bool, float, float]:
    """Order records most urgent first, never in the app's own order.

    What needs the user, then what is broken, coming up, changed, a number; within each, a state
    that failed or waits on someone, then the soonest due, then what serves the user's goals,
    then the largest amount, then the most recently moved.
    """
    signal = item.signal
    due = as_utc(signal.due_at)
    return (
        signal.importance is not SignalImportance.HIGH,
        _QUESTION_ORDER.index(signal.question) if signal.question else len(_QUESTION_ORDER),
        not (signal.state is not None and URGENT_STATE.search(signal.state) is not None),
        due.timestamp() if due is not None else math.inf,
        not _mentions_a_goal(signal, goal_terms),
        -(signal.amount or 0),
        -_touched(item),
    )


#: The questions whose records wait on the user; the rest (changed, numbers, coming up) are news.
_ASKS = frozenset({LearnQuestion.NEEDS_ME, LearnQuestion.BROKEN})


def _item_state(signal: Signal) -> ItemState:
    """Read a record as waiting on the user only when its question asks and its own state agrees.

    A PostHog alert read by a "what is broken" call but showing not_firing is fine: worth knowing at
    most, never a retry (Dec 18 replay). A record read by no question keeps the old reading.
    """
    healthy = signal.state is not None and HEALTHY_STATE.search(signal.state) is not None
    if signal.question is None:
        return ItemState.YOU
    return ItemState.YOU if signal.question in _ASKS and not healthy else ItemState.NOTE


def _merge_key(signal: Signal) -> tuple[str, ...]:
    """Name one thing the same in every app: its link, else its title in plain lowercase words."""
    if signal.url:
        return (signal.url,)
    return tuple(cast("list[str]", TITLE_WORD.findall(signal.title.casefold())))


def _merged(ranked: Sequence[RememberedSignal]) -> list[RememberedSignal]:
    """Keep one record per thing across apps, the most urgent: a Vercel email and a Manufact alert are one line.

    Two records of one app are two things: only another app's record of the same thing merges.
    """
    first_app: dict[tuple[str, ...], str] = {}
    kept: list[RememberedSignal] = []
    for item in ranked:
        key = _merge_key(item.signal)
        app = first_app.setdefault(key, item.signal.integration_id)
        if app == item.signal.integration_id:
            kept.append(item)
    return kept


def app_signal_candidates(
    remembered: Sequence[RememberedSignal], clock: UserClock, goal_terms: Sequence[str]
) -> list[BriefCandidate]:
    """Return one candidate per thing the apps hold, most urgent first, duplicates across apps merged."""
    return [
        BriefCandidate(
            origin=CandidateOrigin.APP_SIGNAL,
            source=item.signal.integration_id,
            app=item.signal.app,
            state=_item_state(item.signal),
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
            seen_before=item.baseline,
        )
        for item in _merged(
            sorted(_newest_per_thread(remembered), key=lambda i: _rank(i, goal_terms))
        )
    ]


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
