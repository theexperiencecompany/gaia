"""Run every connected integration's scout for a brief, and hand the brief what they read.

Scouts are a Pro feature. Each scout replays its recipe's frozen calls with no model; every row
they return is then judged with the rest of the brief's candidates by the criteria each recipe
learned. How one scout's turn goes is scouts.turn; this module runs them together for a brief,
ahead of it, or for an integration just connected.
"""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime

from app.constants.integrations import ReadIssue
from app.constants.scouts import (
    SCOUT_CONCURRENCY,
    SCOUT_TIME_CAP,
    SCOUTS_REFRESHED_KEY,
    SCOUTS_REFRESHED_TTL,
)
from app.constants.user_activity import ActivityStatus
from app.db.redis import AsyncRedisCommands
from app.db.repositories.signal_memory import signal_memory_repository
from app.db.unit_of_work import unit_of_work
from app.decorators.entitlements import is_paid
from app.models.scout_models import (
    RefreshedScouts,
    RememberedSignal,
    ScoutOutcome,
    ScoutResult,
    ScoutSkipReason,
)
from app.models.user_models import UserDocument
from app.services.briefing.scouts.learning import LearnSlot
from app.services.briefing.scouts.memory import remember
from app.services.briefing.scouts.metrics import record_scout_turn
from app.services.briefing.scouts.redis_client import scouts_redis
from app.services.briefing.scouts.tools import ScoutIntegration, scout_integrations
from app.services.briefing.scouts.turn import run_scout, scout_turn
from app.services.integrations.read_status import record_first_read, record_read
from app.services.user_activity.status import activity_status_of
from shared.py.wide_events import log

#: Outcomes whose rows are an app's first read: its backlog, never news.
_FIRST_READS = frozenset({ScoutOutcome.LEARNED, ScoutOutcome.ADOPTED})
#: Outcomes that read the app: each stamps its first read, so a later baseline read is news.
_READ_OUTCOMES = frozenset({*_FIRST_READS, ScoutOutcome.REPLAYED, ScoutOutcome.BASELINE})
#: Skips whose cause another writer owns on the integration's record: the sign-in's status, or
#: a record naming no integration at all.
_NOT_A_READ = frozenset({ScoutSkipReason.SIGNED_OUT, ScoutSkipReason.UNKNOWN_INTEGRATION})


async def _recorded(user_id: str, result: ScoutResult) -> ScoutResult:
    """Record on the integration whether this brief read it, and why not."""
    if result.skip_reason in _NOT_A_READ:
        return result
    if result.outcome is ScoutOutcome.SKIPPED:
        issue = (
            ReadIssue.NO_READ_TOOLS
            if result.skip_reason is ScoutSkipReason.NO_READ_ONLY_TOOLS
            else ReadIssue.READ_FAILED
        )
        await record_read(user_id, result.integration_id, issue)
        return result
    await record_read(user_id, result.integration_id, None)
    return result


async def _scouts_skipped(user_id: str) -> ScoutSkipReason | None:
    """Why this user's brief runs no scouts at all, or None when it does."""
    if not await is_paid(user_id):
        return ScoutSkipReason.FREE_PLAN
    if await activity_status_of(user_id) is ActivityStatus.DORMANT:
        return ScoutSkipReason.DORMANT
    return None


async def run_scouts(user: UserDocument) -> list[ScoutResult]:
    """Run the scout of every connected integration the brief does not cover elsewhere, a few at once."""
    skipped = await _scouts_skipped(user.id)
    if skipped is not None:
        log.set_ns("scouts", skipped=skipped.value)
        return []
    slots = asyncio.Semaphore(SCOUT_CONCURRENCY)
    learn = LearnSlot()
    cap_at = asyncio.get_running_loop().time() + SCOUT_TIME_CAP.total_seconds()

    async def turn(integration: ScoutIntegration) -> ScoutResult:
        # The turn's own timeout starts once it holds a slot; the brief's cap runs throughout.
        async with slots:
            return await scout_turn(user, integration, cap_at, learn)

    turns = await asyncio.gather(*(turn(i) for i in await scout_integrations(user.id)))
    results = list(await asyncio.gather(*(_recorded(user.id, r) for r in turns)))
    for result in results:
        record_scout_turn(result)
    log.set_ns(
        "scouts",
        outcomes={r.integration_id: r.outcome.value for r in results},
        skip_reasons={r.integration_id: r.skip_reason.value for r in results if r.skip_reason},
        baseline_for={r.integration_id: r.missed.value for r in results if r.missed},
        signal_count=sum(len(r.signals) for r in results),
    )
    return results


@unit_of_work
async def _remembered(
    user_id: str, results: list[ScoutResult], seen: datetime
) -> list[RememberedSignal]:
    """Remember every signal and stamp each app's first read together; a first read's rows are its backlog.

    Stamped here, where the rows are remembered, so a read at connect time never uses it up.
    """
    remembered = await remember(user_id, [s for r in results for s in r.signals], seen)
    first_reads: set[str] = set()
    for result in results:
        if result.outcome is ScoutOutcome.REPLAYED and result.complete and result.watched_since:
            await signal_memory_repository.mark_gone(
                user_id, result.integration_id, seen, seen, since=result.watched_since
            )
        if result.outcome not in _READ_OUTCOMES:
            continue
        stamped = await record_first_read(user_id, result.integration_id)
        # A learn or adoption reads a backlog whatever the stamp held; a baseline read only its first time.
        if result.outcome in _FIRST_READS or (result.outcome is ScoutOutcome.BASELINE and stamped):
            first_reads.add(result.integration_id)
    return [
        r.model_copy(update={"baseline": True}) if r.signal.integration_id in first_reads else r
        for r in remembered
    ]


@dataclass(frozen=True)
class ScoutSignals:
    """What the scouts read for one brief: every signal with its memory, and how each app went.

    criteria maps an app's name to how its scout tells what needs the user, for the rows
    its replay returned; the brief's selection judge reads them by it.
    """

    remembered: list[RememberedSignal]
    criteria: dict[str, str]
    results: list[ScoutResult]


def _refreshed() -> AsyncRedisCommands:
    return scouts_redis(
        message="refreshed scout results cannot be kept or taken",
        why="Redis is unavailable, so a brief cannot take the results refreshed ahead of it",
        fix="restore Redis; the brief runs its scouts itself meanwhile",
    )


async def refresh_scouts(user: UserDocument) -> None:
    """Run the user's scouts ahead of their brief and keep the results for it to take."""
    fetched_at = datetime.now(UTC)
    results = await run_scouts(user)
    await _refreshed().setex(
        SCOUTS_REFRESHED_KEY.format(user_id=user.id),
        int(SCOUTS_REFRESHED_TTL.total_seconds()),
        RefreshedScouts(results=results, fetched_at=fetched_at).model_dump_json(),
    )


async def scout_signals(user: UserDocument, now: datetime) -> ScoutSignals:
    """Take the scouts' refreshed results, or run them now, and pair every signal with its memory.

    Refreshed results are taken once: a second brief the same hour runs the scouts again.
    """
    kept = await _refreshed().getdel(SCOUTS_REFRESHED_KEY.format(user_id=user.id))
    log.set_ns("scouts", refreshed_ahead=kept is not None)
    refreshed = RefreshedScouts.model_validate_json(kept) if kept is not None else None
    results = refreshed.results if refreshed is not None else await run_scouts(user)
    seen = refreshed.fetched_at if refreshed is not None else now
    remembered = await _remembered(user.id, results, seen)
    criteria = {r.app: r.criteria.line() for r in results if r.criteria is not None}
    return ScoutSignals(remembered=remembered, criteria=criteria, results=results)


async def learn_connected_integration(
    user: UserDocument, integration_id: str
) -> ScoutResult | None:
    """Scout an integration the user just connected; None when no scout watches it."""
    if await _scouts_skipped(user.id) is not None:
        return None
    integration = next(
        (i for i in await scout_integrations(user.id) if i.integration_id == integration_id),
        None,
    )
    if integration is None:
        return None
    return await _recorded(user.id, await run_scout(user, integration, LearnSlot()))
