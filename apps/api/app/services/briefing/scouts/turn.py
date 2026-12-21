"""One scout's turn in a brief: learn, adopt or replay, and say how the app stood.

The one owner of when an app is learned: a new connection, a reconnect, a tool list or learn
version that changed, or a replay our reading broke (relearned the same morning, inside prep).
An app whose relearn found nothing that answers is broken until one of those changes; there is
no backoff. A utility app is never read.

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
    AppState,
    ScoutDocument,
    ScoutOutcome,
    ScoutResult,
    ScoutSkipReason,
    ScoutStatus,
    Signal,
)
from app.models.user_models import UserDocument
from app.services.briefing.preferences import learn_rules, rules_of
from app.services.briefing.scouts.failure import failure_state
from app.services.briefing.scouts.learn import learn_scout
from app.services.briefing.scouts.recipes import adopt, store_learned
from app.services.briefing.scouts.replay import playbook_user, replay, unread
from app.services.briefing.scouts.tools import ScoutIntegration, ScoutTools, scout_tools
from app.services.mcp.mcp_errors import MCP_SIGNED_OUT_ERRORS, MCPIntegrationNotFoundError
from shared.py.wide_events import log


def skipped(integration: ScoutIntegration, reason: ScoutSkipReason) -> ScoutResult:
    """Return the result of a scout that did not run, with why."""
    return ScoutResult(
        integration_id=integration.integration_id,
        app=integration.name,
        outcome=ScoutOutcome.SKIPPED,
        skip_reason=reason,
    )


def read(
    integration: ScoutIntegration, outcome: ScoutOutcome, signals: list[Signal]
) -> ScoutResult:
    """Return the result of an app that was read: OK with records, QUIET with none."""
    return ScoutResult(
        integration_id=integration.integration_id,
        app=integration.name,
        outcome=outcome,
        signals=signals,
        state=AppState.OK if signals else AppState.QUIET,
    )


def utility(integration: ScoutIntegration) -> ScoutResult:
    """Return the result of an app whose tools read none of the user's own account: nothing to learn."""
    return ScoutResult(
        integration_id=integration.integration_id,
        app=integration.name,
        outcome=ScoutOutcome.UTILITY,
        state=AppState.UTILITY,
    )


async def learn(
    user: UserDocument,
    integration: ScoutIntegration,
    tools: ScoutTools,
    rules: list[str],
    *,
    private: bool = False,
) -> ScoutResult:
    """Learn the app now; a learn that keeps no call leaves the scout broken until something changes.

    private stores the recipe as the user's own: a relearn after their replay broke. A learn
    shaped by the user's rules is always their own, never shared.
    """
    learned = await learn_scout(playbook_user(user), user.id, integration, tools, rules)
    now = datetime.now(UTC)
    if learned.recipe is None:
        await scouts_repository.replace(
            ScoutDocument(
                user_id=user.id,
                integration_id=integration.integration_id,
                status=ScoutStatus.BROKEN,
                tool_fingerprint=tools.fingerprint,
                learned_at=now,
            )
        )
        log.error(
            "briefing.scout_broken",
            integration_id=integration.integration_id,
            problem=learned.problem,
            dropped=learned.dropped,
        )
        return unread(integration, AppState.BROKEN, learned.problem)
    recipe = learned.recipe
    if (private or rules) and recipe.user_id is None:
        recipe = recipe.model_copy(update={"user_id": user.id})
    await store_learned(user.id, recipe)
    if recipe.watch is None:
        return utility(integration)
    return read(integration, ScoutOutcome.LEARNED, learned.signals)


async def _rules_for(user: UserDocument, integration: ScoutIntegration) -> list[str]:
    """Return the user's rules the app's learn follows."""
    return learn_rules(await rules_of(user.id), integration.integration_id)


async def _adopted(
    user: UserDocument, integration: ScoutIntegration, tools: ScoutTools
) -> ScoutResult | None:
    """Take a recipe another user's learn made, with no model call; None when there is none."""
    recipe = await scout_recipes_repository.find_shared(
        integration.integration_id, tools.fingerprint
    )
    if recipe is None:
        return None
    scout = await adopt(user.id, recipe, datetime.now(UTC))
    log.info("briefing.scout_adopted", integration_id=integration.integration_id)
    if scout.status is ScoutStatus.UTILITY:
        return utility(integration)
    result = await replay(user, integration, tools, scout)
    if result.outcome is not ScoutOutcome.REPLAYED:
        return result
    return result.model_copy(update={"outcome": ScoutOutcome.ADOPTED})


async def _tool_list(
    user: UserDocument, integration: ScoutIntegration, scout: ScoutDocument | None
) -> ScoutTools | ScoutResult:
    """Return the app's tools, or the result of an app whose tool list could not be reached."""
    try:
        return await scout_tools(user.id, integration.integration_id)
    except MCPIntegrationNotFoundError:
        # A stale connection record: nothing to scout until the integration changes.
        log.info("briefing.scout_unknown_integration", integration_id=integration.integration_id)
        return skipped(integration, ScoutSkipReason.UNKNOWN_INTEGRATION)
    except MCP_SIGNED_OUT_ERRORS:
        raise
    except Exception as exc:
        # Broad on purpose: a host that fails DNS or times out is the app being unreachable.
        if scout is not None and scout.status is ScoutStatus.UTILITY:
            return utility(integration)
        log.warning(
            "briefing.scout_tools_unreachable",
            integration_id=integration.integration_id,
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return unread(integration, failure_state(exc), f"{type(exc).__name__}: {exc}", 1)


async def run_scout(
    user: UserDocument, integration: ScoutIntegration, *, relearn: bool = False
) -> ScoutResult:
    """Learn, adopt or replay the integration's scout; relearn forces a learn (a reconnect)."""
    scout = await scouts_repository.find_for(user.id, integration.integration_id)
    tools = await _tool_list(user, integration, scout)
    if isinstance(tools, ScoutResult):
        return tools
    if not tools.read_only:
        return skipped(integration, ScoutSkipReason.NO_READ_ONLY_TOOLS)
    result = await _scouted(user, integration, tools, scout, relearn=relearn)
    return result.model_copy(update={"can_write": tools.total > len(tools.read_only)})


async def _scouted(
    user: UserDocument,
    integration: ScoutIntegration,
    tools: ScoutTools,
    scout: ScoutDocument | None,
    *,
    relearn: bool,
) -> ScoutResult:
    if relearn or scout is None or scout.tool_fingerprint != tools.fingerprint:
        rules = await _rules_for(user, integration)
        # A user whose rules shape what the app learns reads no one else's recipe: it ignores them.
        adopted = None if relearn or rules else await _adopted(user, integration, tools)
        return adopted if adopted is not None else await learn(user, integration, tools, rules)
    if scout.status is ScoutStatus.UTILITY:
        return utility(integration)
    if scout.status is ScoutStatus.BROKEN:
        return unread(integration, AppState.BROKEN)
    result = await replay(user, integration, tools, scout)
    if result.state is AppState.BROKEN:
        log.warning(
            "briefing.scout_relearn", integration_id=integration.integration_id, reason=result.error
        )
        return await learn(
            user, integration, tools, await _rules_for(user, integration), private=True
        )
    return result


async def scout_turn(
    user: UserDocument, integration: ScoutIntegration, cap_at: float
) -> ScoutResult:
    """Run one scout until its own timeout or the brief's cap_at (loop time), whichever is first.

    Any failure is that scout's skipped result, never the brief's. A dead sign-in is its own
    state, so the brief can ask for the reconnect that fixes it; a scout the cap stops is too.
    """
    if integration.status == IntegrationStatus.EXPIRED:
        return unread(integration, AppState.SIGNED_OUT)
    now = asyncio.get_running_loop().time()
    # At cap_at == now the deadline below expires at once: the same skip either way.
    if cap_at <= now:  # pragma: no mutate -- equivalent at equality, see above
        return skipped(integration, ScoutSkipReason.OUT_OF_TIME)
    turn_ends = now + SCOUT_TURN_TIMEOUT.total_seconds()
    deadline = asyncio.timeout_at(min(turn_ends, cap_at))
    try:
        async with deadline:
            return await run_scout(user, integration)
    except MCP_SIGNED_OUT_ERRORS:
        return unread(integration, AppState.SIGNED_OUT)
    except Exception as exc:
        # At cap_at == turn_ends both deadlines are one instant; either reading is right.
        if deadline.expired() and cap_at < turn_ends:  # pragma: no mutate -- equivalent at equality
            log.warning("briefing.scout_out_of_time", integration_id=integration.integration_id)
            return skipped(integration, ScoutSkipReason.OUT_OF_TIME)
        # Broad on purpose: an app being down, a bad answer or a timeout must cost the
        # brief this one app's records only. The error still lands on the wide event.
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
            state=AppState.BROKEN,
            error=f"{type(exc).__name__}: {exc}",
        )
