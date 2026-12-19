"""One scout's turn in a brief: adopt a shared recipe, learn, relearn or replay, by what it last froze.

A turn the recipe could not read (no learn yet, a failed learn, a failed replay) reads the app
by its baseline call instead, so a connected app is read every brief.

Each turn runs under its own timeout and the brief's cap. Any failure is that scout's typed
skipped result and an error on the wide event, never a failed brief.
"""

import asyncio
from datetime import UTC, datetime

from app.constants.integrations import IntegrationStatus
from app.constants.scouts import SCOUT_TURN_TIMEOUT
from app.db.repositories.scout_recipes import scout_recipes_repository
from app.db.repositories.scouts import scouts_repository
from app.models.scout_models import (
    ScoutOutcome,
    ScoutRecipeDocument,
    ScoutResult,
    ScoutSkipReason,
    ScoutStatus,
)
from app.models.user_models import UserDocument
from app.services.briefing.scouts.baseline import baseline_read
from app.services.briefing.scouts.learning import (
    LearnSlot,
    learn_on_brief,
    playbook_user,
    relearn,
    skipped,
)
from app.services.briefing.scouts.recipes import adopt
from app.services.briefing.scouts.replay import replay
from app.services.briefing.scouts.tools import ScoutIntegration, ScoutTools, scout_tools
from app.services.briefing.scouts.watch import ScoutSourceFailed
from app.services.mcp.mcp_errors import MCP_SIGNED_OUT_ERRORS, MCPIntegrationNotFoundError
from shared.py.wide_events import log


async def _adopt(
    user: UserDocument,
    integration: ScoutIntegration,
    tools: ScoutTools,
    recipe: ScoutRecipeDocument,
    slot: LearnSlot,
) -> ScoutResult:
    """Take a recipe another user's learn made, with no model call; its first replay is the baseline."""
    scout = await adopt(user.id, recipe, datetime.now(UTC))
    log.info("briefing.scout_adopted", integration_id=integration.integration_id)
    if scout.status is ScoutStatus.NOTHING_TO_WATCH:
        return ScoutResult(
            integration_id=integration.integration_id,
            app=integration.name,
            outcome=ScoutOutcome.NOTHING_TO_WATCH,
        )
    result = await replay(user, integration, tools, scout, slot)
    if result.outcome is not ScoutOutcome.REPLAYED:
        return result
    return result.model_copy(update={"outcome": ScoutOutcome.ADOPTED})


async def run_scout(
    user: UserDocument, integration: ScoutIntegration, slot: LearnSlot
) -> ScoutResult:
    try:
        tools = await scout_tools(user.id, integration.integration_id)
    except MCPIntegrationNotFoundError:
        # A stale connection record: nothing to scout until the integration changes.
        log.info("briefing.scout_unknown_integration", integration_id=integration.integration_id)
        return skipped(integration, ScoutSkipReason.UNKNOWN_INTEGRATION)
    if not tools.read_only:
        return skipped(integration, ScoutSkipReason.NO_READ_ONLY_TOOLS)
    result = await _scouted(user, integration, tools, slot)
    if result.outcome is ScoutOutcome.SKIPPED:
        result = await _baseline(user, integration, tools, result)
    return result.model_copy(update={"can_write": tools.total > len(tools.read_only)})


async def _baseline(
    user: UserDocument, integration: ScoutIntegration, tools: ScoutTools, missed: ScoutResult
) -> ScoutResult:
    """Read the app by its baseline call instead of the recipe that missed it; missed when that fails too."""
    try:
        signals = await baseline_read(playbook_user(user), user.id, integration, tools.read_only)
    except ScoutSourceFailed as exc:
        log.warning(
            "briefing.scout_baseline_failed",
            integration_id=integration.integration_id,
            missed=missed.skip_reason,
            reason=exc.why,
        )
        return missed
    if signals is None:
        return missed
    return ScoutResult(
        integration_id=integration.integration_id,
        app=integration.name,
        outcome=ScoutOutcome.BASELINE,
        signals=signals,
        missed=missed.skip_reason,
        error=missed.error,
    )


async def _scouted(
    user: UserDocument, integration: ScoutIntegration, tools: ScoutTools, slot: LearnSlot
) -> ScoutResult:
    """Learn, relearn or replay the integration's scout, by what it last froze."""
    scout = await scouts_repository.find_for(user.id, integration.integration_id)
    if scout is None or scout.tool_fingerprint != tools.fingerprint:
        recipe = await scout_recipes_repository.find_shared(
            integration.integration_id, tools.fingerprint
        )
        if recipe is not None:
            return await _adopt(user, integration, tools, recipe, slot)
        return await learn_on_brief(user, integration, tools, slot)
    if scout.status is ScoutStatus.NOTHING_TO_WATCH:
        return ScoutResult(
            integration_id=integration.integration_id,
            app=integration.name,
            outcome=ScoutOutcome.NOTHING_TO_WATCH,
        )
    if scout.status is ScoutStatus.LEARN_FAILED:
        recipe = await scout_recipes_repository.find_shared(
            integration.integration_id, tools.fingerprint
        )
        if recipe is not None:
            return await _adopt(user, integration, tools, recipe, slot)
        return await relearn(user, integration, tools, scout, slot)
    return await replay(user, integration, tools, scout, slot)


async def scout_turn(
    user: UserDocument, integration: ScoutIntegration, cap_at: float, slot: LearnSlot
) -> ScoutResult:
    """Run one scout until its own timeout or the brief's cap_at (loop time), whichever is first.

    Any failure is that scout's skipped result, never the brief's. A dead sign-in is its own
    reason, so the brief can ask for the reconnect that fixes it; a scout the cap stops is too.
    """
    if integration.status == IntegrationStatus.EXPIRED:
        return skipped(integration, ScoutSkipReason.SIGNED_OUT)
    now = asyncio.get_running_loop().time()
    # At cap_at == now the deadline below expires at once: the same skip either way.
    if cap_at <= now:  # pragma: no mutate -- equivalent at equality, see above
        return skipped(integration, ScoutSkipReason.OUT_OF_TIME)
    turn_ends = now + SCOUT_TURN_TIMEOUT.total_seconds()
    deadline = asyncio.timeout_at(min(turn_ends, cap_at))
    try:
        async with deadline:
            return await run_scout(user, integration, slot)
    except MCP_SIGNED_OUT_ERRORS:
        return skipped(integration, ScoutSkipReason.SIGNED_OUT)
    except Exception as exc:
        # At cap_at == turn_ends both deadlines are one instant; either reading is right.
        if deadline.expired() and cap_at < turn_ends:  # pragma: no mutate -- equivalent at equality
            log.warning("briefing.scout_out_of_time", integration_id=integration.integration_id)
            return skipped(integration, ScoutSkipReason.OUT_OF_TIME)
        # Broad on purpose: an app being down, a bad report or a timeout must cost the
        # brief this one app's signals only. The error still lands on the wide event.
        log.error(
            "briefing.scout_failed",
            integration_id=integration.integration_id,
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return ScoutResult(
            integration_id=integration.integration_id,
            app=integration.name,
            outcome=ScoutOutcome.SKIPPED,
            skip_reason=ScoutSkipReason.FAILED,
            error=f"{type(exc).__name__}: {exc}",
        )
