"""Replay a scout's recipe with no model, and relearn the user's scout when its recipe fails them.

An app that does not answer keeps its scout until it has failed several briefs in a row; a result
whose shape moved counts against the recipe at once.
"""

from datetime import UTC, datetime

from app.constants.scouts import SCOUT_REPLAY_FAILURES_BEFORE_RELEARN
from app.db.repositories.scouts import scouts_repository
from app.db.unit_of_work import unit_of_work
from app.models.scout_models import ScoutDocument, ScoutOutcome, ScoutResult, ScoutSkipReason
from app.models.user_models import UserDocument
from app.services.briefing.scouts.args import CallContext
from app.services.briefing.scouts.learning import LearnSlot, playbook_user, relearn
from app.services.briefing.scouts.recipes import Relearn, recipe_failed, watch_of
from app.services.briefing.scouts.tools import ScoutIntegration, ScoutTools
from app.services.briefing.scouts.watch import FrozenWatch, ScoutSourceFailed, watch
from app.services.workflow.playbook.evaluator import PlaceholderError
from shared.py.wide_events import log


@unit_of_work
async def _count_failure(scout: ScoutDocument) -> Relearn | None:
    """Store the scout's counted failure; once it has failed enough briefs, fail its recipe and return what the relearn may write."""
    await scouts_repository.replace(scout)
    if scout.failed_replays < SCOUT_REPLAY_FAILURES_BEFORE_RELEARN:
        return None
    return await recipe_failed(scout)


async def _source_failed(
    user: UserDocument,
    integration: ScoutIntegration,
    tools: ScoutTools,
    scout: ScoutDocument,
    exc: ScoutSourceFailed,
    slot: LearnSlot,
) -> ScoutResult:
    """Keep the scout through an app that did not answer; relearn once it has failed for briefs."""
    scout = scout.model_copy(update={"failed_replays": scout.failed_replays + 1})
    relearn_as = await _count_failure(scout)
    log.warning(
        "briefing.scout_source_failed",
        integration_id=integration.integration_id,
        failed_replays=scout.failed_replays,
        reason=exc.why,
    )
    if relearn_as is not None:
        return await relearn(user, integration, tools, scout, slot, relearn_as)
    return ScoutResult(
        integration_id=integration.integration_id,
        app=integration.name,
        outcome=ScoutOutcome.SKIPPED,
        skip_reason=ScoutSkipReason.SOURCE_FAILED,
        error=exc.why,
    )


async def replay(
    user: UserDocument,
    integration: ScoutIntegration,
    tools: ScoutTools,
    scout: ScoutDocument,
    slot: LearnSlot,
) -> ScoutResult:
    """Replay a watching scout; a moved result shape relearns the scout for that user at once."""
    frozen = await watch_of(scout)
    try:
        watched = await watch(
            playbook_user(user),
            user.id,
            FrozenWatch(integration, frozen, CallContext(integration.account, datetime.now(UTC))),
            tools.read_only,
        )
    except ScoutSourceFailed as exc:
        return await _source_failed(user, integration, tools, scout, exc, slot)
    except PlaceholderError as exc:
        log.warning(
            "briefing.scout_relearn",
            integration_id=integration.integration_id,
            reason=str(exc),
            error_type=type(exc).__name__,
        )
        return await relearn(user, integration, tools, scout, slot, await recipe_failed(scout))
    cleared = scout.model_copy(
        update={"failed_replays": 0, "failed_learns": 0, "next_learn_at": None}
    )
    if cleared != scout:
        await scouts_repository.replace(cleared)
    return ScoutResult(
        integration_id=integration.integration_id,
        app=integration.name,
        outcome=ScoutOutcome.REPLAYED,
        signals=watched.signals,
        complete=watched.complete,
        watched_since=scout.learned_at,
    )
