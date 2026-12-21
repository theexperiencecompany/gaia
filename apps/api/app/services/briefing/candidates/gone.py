"""Scout rows gone since the last brief: closed, done or out of the user's view, by a complete read of their app."""

from collections.abc import Mapping
from datetime import datetime

from app.agents.prompts.brief_fact_prompts import GONE_DETAIL
from app.constants.briefing import BriefOutcome
from app.db.repositories.signal_memory import signal_memory_repository
from app.models.brief_candidate_models import BriefCandidate, CandidateOrigin, OutsideRef
from app.models.brief_item_models import ItemState


async def gone_candidates(
    user_id: str, since: datetime, apps: Mapping[str, str]
) -> list[BriefCandidate]:
    """Return one look-back candidate per scout row a complete read found gone since since.

    apps names each integration the brief read; a row whose app was not read this run (its
    subscription lapsed since the read that marked it) is left for the run that reads it again.
    """
    return [
        BriefCandidate(
            origin=CandidateOrigin.APP_SIGNAL,
            source=memory.integration_id,
            app=apps[memory.integration_id],
            state=ItemState.LOOKBACK,
            outcome=BriefOutcome.CHANGED,
            title=memory.last_title or memory.external_id,
            detail=GONE_DETAIL.format(
                app=apps[memory.integration_id], state=memory.gone_state or "open"
            ),
            ref=OutsideRef(integration_id=memory.integration_id, external_id=memory.external_id),
            gone=True,
        )
        for memory in await signal_memory_repository.find_gone_since(user_id, since)
        if memory.integration_id in apps
    ]
