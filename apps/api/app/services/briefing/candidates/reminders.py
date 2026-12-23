"""Reminders due today as candidates: what the user asked to be reminded of."""

from collections.abc import Sequence
from datetime import datetime

from app.constants.briefing import GAIA_APP_NAME, GAIA_SOURCE, BriefAction
from app.models.brief_candidate_models import (
    BriefCandidate,
    CandidateOrigin,
    GaiaRef,
    GaiaRefKind,
)
from app.models.brief_item_models import ItemState
from app.models.brief_task_models import BriefTask


def reminder_candidates(
    reminders: Sequence[BriefTask], day_start: datetime, day_end: datetime
) -> list[BriefCandidate]:
    """Return each reminder that rings between the user's local day start and end, soonest first."""
    today = [r for r in reminders if r.due_at is not None and day_start <= r.due_at < day_end]
    return [
        BriefCandidate(
            origin=CandidateOrigin.REMINDER,
            source=GAIA_SOURCE,
            app=GAIA_APP_NAME,
            seen_as=GaiaRef(kind=GaiaRefKind.TASK, id=reminder.id),
            state=ItemState.YOU,
            title=reminder.title,
            detail=reminder.details,
            due_at=reminder.due_at,
            action=BriefAction.ATTEND,
        )
        for reminder in sorted(today, key=lambda r: (r.due_at, r.id))
    ]
