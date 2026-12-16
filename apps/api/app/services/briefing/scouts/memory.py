"""Signal memory: pair today's signals with what earlier briefs saw and said about them."""

from collections.abc import Sequence
from datetime import datetime

from app.db.repositories.signal_memory import signal_memory_repository
from app.models.scout_models import (
    RememberedSignal,
    Signal,
    SignalChanges,
    SignalMemoryDocument,
    assignees_of,
)
from app.utils.timezone import as_utc


async def remember(
    user_id: str, signals: Sequence[Signal], now: datetime
) -> list[RememberedSignal]:
    """Return each signal with its memory as it stood before today and what changed, then record today's sighting."""
    known = {
        (memory.integration_id, memory.external_id): memory
        for memory in await signal_memory_repository.find_for(user_id, signals)
    }
    remembered: list[RememberedSignal] = []
    for signal in signals:
        memory = known.get((signal.integration_id, signal.external_id))
        moved = memory is not None and memory.last_state not in (None, signal.state)
        remembered.append(
            RememberedSignal(
                signal=signal,
                memory=memory,
                previous_state=memory.last_state if memory is not None and moved else None,
                previous=changes(signal, memory) if memory is not None else None,
            )
        )
    await signal_memory_repository.record_signals(user_id, signals, now)
    return remembered


def changes(signal: Signal, memory: SignalMemoryDocument) -> SignalChanges | None:
    """Return what memory held for each tracked field that changed since; None when none did or memory held none."""
    # A row remembered before its fields were tracked has no title on record and no history.
    if memory.last_title is None:
        return None
    due_before, due_now = as_utc(memory.last_due_at), as_utc(signal.due_at)
    found = SignalChanges(
        due_at=due_before if due_now is not None and due_before not in (None, due_now) else None,
        due_cleared=due_before is not None and due_now is None,
        title=memory.last_title if memory.last_title != signal.title else None,
        assignees=memory.last_assignees if memory.last_assignees != assignees_of(signal) else None,
        amount=memory.last_amount
        if memory.last_amount is not None and memory.last_amount != signal.amount
        else None,
    )
    return found if found != SignalChanges() else None
