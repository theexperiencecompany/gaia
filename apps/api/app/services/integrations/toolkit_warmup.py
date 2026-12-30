"""Async background pre-warming for a user's connected Composio toolkits.

Startup only indexes raw Composio metadata so RSS stays low, leaving executable
StructuredTools unmaterialized until a toolkit's first turn in this worker.
Scheduling pre-warming on session bootstrap materializes a user's connected
toolkits off the critical path before their first chat message arrives.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
import time
from weakref import WeakKeyDictionary

from app.agents.core.subagents.provider_subagents import register_composio_subagent_tools
from app.agents.core.subagents.registry import get_subagent_by_id
from app.agents.tools.core.registry import ToolRegistry, get_tool_registry
from app.config.oauth_config import get_integration_by_id
from app.config.settings import settings
from app.constants.integrations import MANAGED_BY_COMPOSIO
from app.constants.log_tags import LogTag
from app.constants.providers import CredentialProviderName
from app.models.subagent_models import Subagent
from app.services.integrations.integration_status import get_live_connected_integration_ids
from app.services.providers.provider_credentials_service import (
    is_usable,
    resolve as resolve_provider_config,
    resolved_config,
    resolved_configs,
)
from app.utils.exceptions import ProviderNotConfiguredError
from shared.py.wide_events import UserContext, log, spawn_logged_task

WARMUP_COOLDOWN_SECONDS = 600.0
WARMUP_CONCURRENCY = 4
MAX_TRACKED_USERS = 2048

_inflight_users: set[str] = set()
_inflight_toolkits: set[str] = set()
_last_warmed_at: OrderedDict[str, float] = OrderedDict()
_loop_semaphores: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    WeakKeyDictionary()
)


class _ToolkitOutcome(StrEnum):
    """Per-toolkit result of one background registration attempt."""

    WARMED = "warmed"
    SKIPPED = "skipped"
    FAILED = "failed"


@dataclass(frozen=True)
class WarmupStats:
    """Summary counts for one user toolkit pre-warm pass."""

    warmed: int = 0
    skipped: int = 0
    failed: int = 0
    duration_ms: float = 0.0


def reset_warmup_state() -> None:
    """Clear in-process warmup dedupe, cooldown, and semaphore state."""
    _inflight_users.clear()
    _inflight_toolkits.clear()
    _last_warmed_at.clear()
    _loop_semaphores.clear()


def _get_semaphore() -> asyncio.Semaphore:
    """Return the shared bounded concurrency semaphore for the running event loop."""
    loop = asyncio.get_running_loop()
    semaphore = _loop_semaphores.get(loop)
    if semaphore is None:
        semaphore = asyncio.Semaphore(WARMUP_CONCURRENCY)
        _loop_semaphores[loop] = semaphore
    return semaphore


def _composio_may_be_configured() -> bool:
    """Return False when Composio is definitely unconfigured in this process."""
    config = resolved_config(CredentialProviderName.COMPOSIO)
    if is_usable(CredentialProviderName.COMPOSIO, config):
        return True
    # Runtime-stored credentials may exist in Postgres until first async resolve.
    return (
        settings.deployment.runtime_credentials
        and CredentialProviderName.COMPOSIO not in resolved_configs
    )


def _in_cooldown(user_id: str, now: float) -> bool:
    """Return True when user_id completed a warmup within the cooldown window."""
    last = _last_warmed_at.get(user_id)
    if last is None:
        return False
    if (now - last) < WARMUP_COOLDOWN_SECONDS:
        _last_warmed_at.move_to_end(user_id)
        return True
    return False


def _record_warmed(user_id: str, now: float) -> None:
    """Record a completed warmup timestamp in a bounded LRU map."""
    _last_warmed_at[user_id] = now
    _last_warmed_at.move_to_end(user_id)
    while len(_last_warmed_at) > MAX_TRACKED_USERS:
        _last_warmed_at.popitem(last=False)


def _composio_candidates(integration_ids: Sequence[str]) -> list[tuple[str, Subagent]]:
    """Resolve connected integration ids to unique Composio (toolkit, subagent) pairs."""
    seen_toolkits: set[str] = set()
    candidates: list[tuple[str, Subagent]] = []
    for integration_id in integration_ids:
        subagent = get_subagent_by_id(integration_id)
        if subagent is None or not subagent.available or subagent.managed_by != MANAGED_BY_COMPOSIO:
            continue
        integration = get_integration_by_id(subagent.id)
        if integration is None or not integration.available or integration.composio_config is None:
            continue
        toolkit = integration.composio_config.toolkit
        if toolkit in seen_toolkits:
            continue
        seen_toolkits.add(toolkit)
        candidates.append((toolkit, subagent))
    return candidates


def _claim_unregistered_toolkits(
    candidates: Sequence[tuple[str, Subagent]],
    tool_registry: ToolRegistry,
) -> tuple[list[tuple[str, Subagent]], int]:
    """Split candidates into newly claimed toolkits to register and already-warm skips."""
    to_warm: list[tuple[str, Subagent]] = []
    skipped = 0
    for toolkit, subagent in candidates:
        if tool_registry.get_category(toolkit) is not None or toolkit in _inflight_toolkits:
            skipped += 1
            continue
        _inflight_toolkits.add(toolkit)
        to_warm.append((toolkit, subagent))
    return to_warm, skipped


async def _warm_one_toolkit(
    toolkit: str,
    subagent: Subagent,
    tool_registry: ToolRegistry,
    semaphore: asyncio.Semaphore,
) -> _ToolkitOutcome:
    """Register one Composio toolkit under the bounded concurrency semaphore."""
    try:
        async with semaphore:
            if tool_registry.get_category(toolkit) is not None:
                return _ToolkitOutcome.SKIPPED
            await register_composio_subagent_tools(subagent, tool_registry)
            return _ToolkitOutcome.WARMED
    except ProviderNotConfiguredError:
        log.info(
            f"{LogTag.TOOL} Toolkit warmup skipped because Composio is not configured",
            toolkit=toolkit,
        )
        return _ToolkitOutcome.SKIPPED
    except Exception as e:
        log.warning(
            f"{LogTag.TOOL} Background toolkit warmup failed",
            toolkit=toolkit,
            integration_id=subagent.id,
            error_type=type(e).__name__,
            error=str(e),
        )
        return _ToolkitOutcome.FAILED
    finally:
        _inflight_toolkits.discard(toolkit)


def _record_summary(stats: WarmupStats) -> None:
    """Attach warmup summary counts and timing to the active wide event."""
    log.set(
        toolkit_warmup={
            "warmed": stats.warmed,
            "skipped": stats.skipped,
            "failed": stats.failed,
            "duration_ms": stats.duration_ms,
        }
    )


async def warm_user_toolkits(
    user_id: str,
    *,
    connected_integration_ids: Sequence[str] | None = None,
) -> WarmupStats:
    """Materialize unregistered Composio toolkits connected by user_id."""
    started = time.perf_counter()
    if settings.GAIA_SIM_MODE:
        return WarmupStats()
    if not is_usable(
        CredentialProviderName.COMPOSIO,
        await resolve_provider_config(CredentialProviderName.COMPOSIO),
    ):
        stats = WarmupStats()
        _record_summary(stats)
        return stats

    ids = (
        list(connected_integration_ids)
        if connected_integration_ids is not None
        else list(await get_live_connected_integration_ids(user_id))
    )
    candidates = _composio_candidates(ids)
    tool_registry = await get_tool_registry()
    to_warm, skipped = _claim_unregistered_toolkits(candidates, tool_registry)

    outcomes: list[_ToolkitOutcome] = []
    if to_warm:
        semaphore = _get_semaphore()
        try:
            outcomes = list(
                await asyncio.gather(
                    *(
                        _warm_one_toolkit(toolkit, subagent, tool_registry, semaphore)
                        for toolkit, subagent in to_warm
                    )
                )
            )
        finally:
            for toolkit, _ in to_warm:
                _inflight_toolkits.discard(toolkit)

    duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
    stats = WarmupStats(
        warmed=sum(1 for outcome in outcomes if outcome is _ToolkitOutcome.WARMED),
        skipped=skipped + sum(1 for outcome in outcomes if outcome is _ToolkitOutcome.SKIPPED),
        failed=sum(1 for outcome in outcomes if outcome is _ToolkitOutcome.FAILED),
        duration_ms=duration_ms,
    )
    _record_summary(stats)
    return stats


async def _run_user_warmup(
    user_id: str,
    connected_integration_ids: tuple[str, ...] | None,
) -> None:
    """Run one guarded warmup pass and stamp cooldown on normal completion."""
    completed = False
    try:
        await warm_user_toolkits(
            user_id,
            connected_integration_ids=connected_integration_ids,
        )
        completed = True
    except Exception as e:
        log.warning(
            f"{LogTag.TOOL} Background user toolkit warmup aborted",
            user_id=user_id,
            error_type=type(e).__name__,
            error=str(e),
        )
    finally:
        if completed:
            _record_warmed(user_id, time.monotonic())
        _inflight_users.discard(user_id)


def schedule_user_toolkit_warmup(
    user_id: str,
    *,
    connected_integration_ids: Sequence[str] | None = None,
) -> bool:
    """Spawn a deduplicated background task warming user_id's connected toolkits.

    Returns True when a new background task was scheduled and False when skipped
    due to sim mode, missing Composio configuration, no running loop, inflight
    deduplication, or cooldown.
    """
    if not user_id or settings.GAIA_SIM_MODE or not _composio_may_be_configured():
        return False
    if connected_integration_ids is not None and not _composio_candidates(
        connected_integration_ids
    ):
        return False
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    if user_id in _inflight_users or _in_cooldown(user_id, time.monotonic()):
        return False

    snapshot = tuple(connected_integration_ids) if connected_integration_ids is not None else None
    _inflight_users.add(user_id)
    try:
        spawn_logged_task(
            "toolkit_warmup",
            _run_user_warmup(user_id, snapshot),
            user=UserContext(id=user_id),
        )
    except Exception:
        _inflight_users.discard(user_id)
        raise
    return True
