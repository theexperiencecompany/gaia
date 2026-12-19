"""Start a scout's learn on a brief: one per brief, on the day's budget, backing off after a failure.

A learn that fails waits out a backoff and never discards a working scout: it keeps the recipe
it replays meanwhile. These limits only pace learning: an app with no learn this brief is still
read, by its baseline call (scouts.baseline).
"""

from dataclasses import dataclass
from datetime import UTC, datetime

from app.constants.scouts import SCOUT_RELEARN_BACKOFF
from app.db.repositories.scouts import scouts_repository
from app.models.scout_models import (
    ScoutDocument,
    ScoutOutcome,
    ScoutResult,
    ScoutSkipReason,
    ScoutStatus,
)
from app.models.user_models import UserDocument
from app.services.briefing.scouts.learn import learn_scout
from app.services.briefing.scouts.recipes import Relearn, store_learned
from app.services.briefing.scouts.spend import start_learn
from app.services.briefing.scouts.tools import ScoutIntegration, ScoutTools
from app.services.mcp.mcp_errors import MCP_SIGNED_OUT_ERRORS
from app.services.workflow.playbook.evaluator import PlaybookUser
from app.utils.timezone import Timezone
from shared.py.wide_events import log


@dataclass(slots=True)
class LearnSlot:
    """The one learn a brief may start: the first scout that needs one takes it, the rest wait."""

    taken: bool = False

    def take(self) -> bool:
        """Claim the slot; False when an earlier scout already has."""
        if self.taken:
            return False
        self.taken = True
        return True


def playbook_user(user: UserDocument) -> PlaybookUser:
    """Return the user as a replay sees them: email, name (empty when unset) and timezone (UTC when unset)."""
    return PlaybookUser(
        email=user.email,
        name=user.name or "",
        timezone=user.timezone or Timezone.utc().value,
    )


def skipped(integration: ScoutIntegration, reason: ScoutSkipReason) -> ScoutResult:
    """Return the result of a scout that did not run, with why."""
    return ScoutResult(
        integration_id=integration.integration_id,
        app=integration.name,
        outcome=ScoutOutcome.SKIPPED,
        skip_reason=reason,
    )


async def _record_failed_learn(
    user_id: str, tools: ScoutTools, stale: ScoutDocument | None, now: datetime
) -> None:
    """Back off the next learn; a working scout keeps its frozen calls, any other waits failed."""
    same = stale if stale is not None and stale.tool_fingerprint == tools.fingerprint else None
    streak = (same.failed_learns if same is not None else 0) + 1
    wait = SCOUT_RELEARN_BACKOFF[min(streak, len(SCOUT_RELEARN_BACKOFF)) - 1]
    if same is not None and same.status is ScoutStatus.WATCHING:
        await scouts_repository.replace(
            same.model_copy(update={"failed_learns": streak, "next_learn_at": now + wait})
        )
        return
    await scouts_repository.replace(
        ScoutDocument(
            user_id=user_id,
            integration_id=tools.integration_id,
            status=ScoutStatus.LEARN_FAILED,
            tool_fingerprint=tools.fingerprint,
            learned_at=now,
            failed_learns=streak,
            next_learn_at=now + wait,
        )
    )


def _learn_failed(integration: ScoutIntegration, why: str | None) -> ScoutResult:
    return ScoutResult(
        integration_id=integration.integration_id,
        app=integration.name,
        outcome=ScoutOutcome.SKIPPED,
        skip_reason=ScoutSkipReason.LEARN_FAILED,
        error=why,
    )


async def learn_on_brief(
    user: UserDocument,
    integration: ScoutIntegration,
    tools: ScoutTools,
    slot: LearnSlot,
    stale: ScoutDocument | None = None,
    relearn_as: Relearn = Relearn.RECIPE,
) -> ScoutResult:
    """Learn the scout once; a learn that freezes nothing, or raises, starts or extends a backoff.

    A Relearn.PRIVATE learn stores the recipe as the user's own even when it is shape-only.

    A brief's second learn waits for a later brief, so one brief never pays for several. A dead
    sign-in raises; any other failed learn is a LEARN_FAILED skip.
    """
    if not slot.take():
        return skipped(integration, ScoutSkipReason.LEARN_DEFERRED)
    spend = await start_learn(user.id)
    if spend is None:
        return skipped(integration, ScoutSkipReason.BUDGET)
    now = datetime.now(UTC)
    try:
        learned = await learn_scout(playbook_user(user), user.id, integration, tools, spend)
    except MCP_SIGNED_OUT_ERRORS:
        raise
    except Exception as exc:
        # Broad on purpose: a learn that raises (a report that fails validation, a timeout)
        # is a failed learn, backed off, and the app falls back to its baseline read.
        await _record_failed_learn(user.id, tools, stale, now)
        log.error(
            "briefing.scout_learn_failed",
            integration_id=integration.integration_id,
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return _learn_failed(integration, f"{type(exc).__name__}: {exc}")
    if learned.recipe is None:
        await _record_failed_learn(user.id, tools, stale, now)
        if not learned.signals:
            # Neither a recipe nor a found item: the learn read nothing the brief can use.
            return _learn_failed(integration, learned.freeze_problem)
        watch = None
    else:
        recipe = learned.recipe
        if relearn_as is Relearn.PRIVATE:
            recipe = recipe.model_copy(update={"user_id": user.id})
        await store_learned(user.id, recipe)
        watch = recipe.watch
    nothing = learned.recipe is not None and watch is None
    return ScoutResult(
        integration_id=integration.integration_id,
        app=integration.name,
        outcome=ScoutOutcome.NOTHING_TO_WATCH if nothing else ScoutOutcome.LEARNED,
        signals=learned.signals,
        criteria=watch.criteria if watch is not None else None,
    )


async def relearn(
    user: UserDocument,
    integration: ScoutIntegration,
    tools: ScoutTools,
    scout: ScoutDocument,
    slot: LearnSlot,
    relearn_as: Relearn = Relearn.RECIPE,
) -> ScoutResult:
    """Learn a stored scout again, unless its last failed learn is still backing off."""
    if scout.next_learn_at is not None and datetime.now(UTC) < scout.next_learn_at:
        return skipped(integration, ScoutSkipReason.BACKOFF)
    return await learn_on_brief(user, integration, tools, slot, scout, relearn_as)
