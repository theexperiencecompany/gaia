"""Replay a scout's recipe with no model, and say how the app stood when it could not be read.

A read that fails is classified once (scouts.failure): signed out and not shared are asks, broken
is relearned by the turn the same morning, and down keeps the recipe and counts the briefs in a
row the app has not answered.
"""

from datetime import UTC, datetime

from app.db.repositories.scouts import scouts_repository
from app.models.scout_models import (
    AppState,
    ScoutDocument,
    ScoutOutcome,
    ScoutResult,
    ScoutSkipReason,
)
from app.models.user_models import UserDocument
from app.services.briefing.clock import resolve_clock
from app.services.briefing.scouts.args import CallContext
from app.services.briefing.scouts.failure import failure_state
from app.services.briefing.scouts.recipes import watch_of
from app.services.briefing.scouts.tools import ScoutIntegration, ScoutTools
from app.services.briefing.scouts.watch import FrozenWatch, ScoutSourceFailed, watch
from app.services.workflow.playbook.evaluator import PlaceholderError, PlaybookUser
from app.utils.timezone import Timezone

#: The skip reason each unread state is counted under.
_SKIPS = {
    AppState.SIGNED_OUT: ScoutSkipReason.SIGNED_OUT,
    AppState.NOT_SHARED: ScoutSkipReason.NOT_SHARED,
    AppState.BROKEN: ScoutSkipReason.BROKEN,
    AppState.DOWN: ScoutSkipReason.DOWN,
}


def playbook_user(user: UserDocument) -> PlaybookUser:
    """Return the user as a replay sees them: email, name (empty when unset) and timezone (UTC when unset)."""
    return PlaybookUser(
        email=user.email,
        name=user.name or "",
        timezone=user.timezone or Timezone.utc().value,
    )


def down_days(scout: ScoutDocument, user: UserDocument) -> int:
    """Count the user's days, this one included, the app has gone without answering."""
    if scout.down_since is None:
        return 1
    clock = resolve_clock(user.timezone)
    return (clock.today - clock.day_of(scout.down_since)).days + 1


def unread(
    integration: ScoutIntegration, state: AppState, error: str | None = None, days: int = 0
) -> ScoutResult:
    """Return the result of an app that could not be read this brief, in the state that says why."""
    return ScoutResult(
        integration_id=integration.integration_id,
        app=integration.name,
        outcome=ScoutOutcome.SKIPPED,
        skip_reason=_SKIPS[state],
        state=state,
        error=error,
        down_days=days,
    )


async def _not_read(
    user: UserDocument, integration: ScoutIntegration, scout: ScoutDocument, error: Exception
) -> ScoutResult:
    state = failure_state(error)
    days = 0
    if state is AppState.DOWN:
        days = down_days(scout, user)
        if scout.down_since is None:
            await scouts_repository.replace(
                scout.model_copy(update={"down_since": datetime.now(UTC)})
            )
    return unread(integration, state, str(error), days)


async def replay(
    user: UserDocument, integration: ScoutIntegration, tools: ScoutTools, scout: ScoutDocument
) -> ScoutResult:
    """Replay a watching scout's calls; a read that fails says why in its state."""
    frozen = FrozenWatch(
        integration, await watch_of(scout), CallContext(integration.account, datetime.now(UTC))
    )
    try:
        watched = await watch(playbook_user(user), user.id, frozen, tools.read_only)
    except (ScoutSourceFailed, PlaceholderError) as exc:
        return await _not_read(user, integration, scout, exc)
    if scout.down_since is not None:
        await scouts_repository.replace(scout.model_copy(update={"down_since": None}))
    return ScoutResult(
        integration_id=integration.integration_id,
        app=integration.name,
        outcome=ScoutOutcome.REPLAYED,
        signals=watched.signals,
        state=AppState.OK if watched.signals else AppState.QUIET,
        complete=watched.complete,
        watched_since=scout.learned_at,
    )
