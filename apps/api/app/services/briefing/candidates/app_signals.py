"""App signals as candidates: what the scouts found in the user's connected apps."""

from collections.abc import Sequence
from datetime import datetime
import math

from app.models.brief_candidate_models import BriefCandidate, CandidateOrigin, OutsideRef
from app.models.brief_item_models import ItemState
from app.models.scout_models import RememberedSignal, SignalImportance
from app.services.briefing.clock import UserClock
from app.services.briefing.scouts.facts import memory_note
from app.utils.timezone import as_utc


def _detail(item: RememberedSignal, clock: UserClock) -> str:
    signal = item.signal
    parts = [signal.kind]
    if signal.state:
        parts.append(f"{signal.app} shows it as {signal.state}")
    if signal.why:
        parts.append(f"why: {signal.why}")
    parts.append(memory_note(item, clock))
    return " | ".join(parts)


def _rank(item: RememberedSignal) -> tuple[bool, float]:
    """Order signals by the scout's urgency, then by how recently the app saw them move, undated last."""
    return (item.signal.importance is not SignalImportance.HIGH, -_touched(item))


def _passed_over(item: RememberedSignal, last_brief: datetime | None) -> bool:
    """Whether the last stored brief weighed this undated row, left it out, and nothing changed since.

    last_brief is when the last stored brief was made: a row first read after it, by a run that
    never went out, was never weighed, and before any brief nothing was.
    """
    memory, signal = item.memory, item.signal
    if last_brief is None or memory is None or memory.times_shown:
        return False
    if memory.last_state != signal.state:
        return False
    first, updated, seen = (
        as_utc(memory.first_seen),
        as_utc(signal.updated_at),
        as_utc(memory.last_seen),
    )
    weighed = first is not None and first < last_brief
    edited_since = updated is not None and seen is not None and updated > seen
    return weighed and signal.due_at is None and not edited_since


def app_signal_candidates(
    remembered: Sequence[RememberedSignal], clock: UserClock, last_brief: datetime | None
) -> list[BriefCandidate]:
    """Return one candidate per signal not passed over before, important then most recently moved first."""
    return [
        BriefCandidate(
            origin=CandidateOrigin.APP_SIGNAL,
            source=item.signal.integration_id,
            app=item.signal.app,
            state=ItemState.YOU,
            title=item.signal.title,
            detail=_detail(item, clock),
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
            moved=item.previous_state is not None,
            seen_before=item.baseline or _seen_before(item, last_brief),
        )
        for item in sorted(_newest_per_thread(remembered), key=_rank)
        if not _passed_over(item, last_brief)
    ]


def _seen_before(item: RememberedSignal, last_brief: datetime | None) -> bool:
    """Whether a brief before this one already saw the row as it stands: first seen before it, unedited since."""
    memory, signal = item.memory, item.signal
    if last_brief is None or memory is None or item.previous_state is not None:
        return False
    first, updated = as_utc(memory.first_seen), as_utc(signal.updated_at)
    edited_since = updated is not None and updated > last_brief
    return first is not None and first < last_brief and not edited_since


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
