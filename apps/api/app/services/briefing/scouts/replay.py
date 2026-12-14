"""Replay a scout's recipe with no model, and relearn the recipe once enough of its users fail it.

An app that does not answer keeps its scout until it has failed several briefs in a row; a result
whose shape moved counts against the recipe at once.
"""

from app.constants.scouts import SCOUT_REPLAY_FAILURES_BEFORE_RELEARN
from app.db.repositories.scouts import scouts_repository
from app.db.unit_of_work import unit_of_work
from app.models.scout_models import ScoutDocument, ScoutOutcome, ScoutResult, ScoutSkipReason
from app.models.user_models import UserDocument
from app.services.briefing.scouts.learning import LearnSlot, playbook_user, relearn
from app.services.briefing.scouts.recipes import recipe_failed, watch_of
from app.services.briefing.scouts.tools import ScoutIntegration, ScoutTools
from app.services.briefing.scouts.watch import FrozenWatch, ScoutSourceFailed, watch
from app.services.workflow.playbook.evaluator import PlaceholderError
from shared.py.wide_events import log


@unit_of_work
async def _count_failure(scout: ScoutDocument) -> bool:
    """Store the scout's counted failure; True when that exhausts its recipe, which is then failed for relearning."""
    await scouts_repository.replace(scout)
    exhausted = scout.failed_replays >= SCOUT_REPLAY_FAILURES_BEFORE_RELEARN
    return exhausted and await recipe_failed(scout)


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
    relearning = await _count_failure(scout)
    log.warning(
        "briefing.scout_source_failed",
        integration_id=integration.integration_id,
        failed_replays=scout.failed_replays,
        reason=exc.why,
    )
    if relearning:
        return await relearn(user, integration, tools, scout, slot)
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
    """Replay a watching scout; a moved result shape relearns its recipe once enough users hit it."""
    frozen = await watch_of(scout)
    try:
        signals = await watch(
            playbook_user(user),
            user.id,
            FrozenWatch(integration, frozen.playbook, frozen.sources),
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
        if await recipe_failed(scout):
            return await relearn(user, integration, tools, scout, slot)
        return ScoutResult(
            integration_id=integration.integration_id,
            app=integration.name,
            outcome=ScoutOutcome.SKIPPED,
            skip_reason=ScoutSkipReason.SOURCE_FAILED,
            error=str(exc),
        )
    cleared = scout.model_copy(
        update={"failed_replays": 0, "failed_learns": 0, "next_learn_at": None}
    )
    if cleared != scout:
        await scouts_repository.replace(cleared)
    return ScoutResult(
        integration_id=integration.integration_id,
        app=integration.name,
        outcome=ScoutOutcome.REPLAYED,
        signals=signals,
        criteria=frozen.criteria,
    )
