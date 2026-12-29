"""Layer 3 — _reuse_cached_entry: conditional set_timeout (#7) + health/canary evict.

Patches the surrounding probes so each test isolates one branch. Asserts on the
real set_timeout call count and real pool state.
"""

from __future__ import annotations

import asyncio
from contextlib import AbstractContextManager
import time
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, patch
import uuid

from e2b import AsyncSandbox, NotFoundException, SandboxState
import pytest
from tests._harness.waits import never
from tests.helpers import captured_wide_event

from app.config.settings import settings
from app.constants.log_tags import LogTag
from app.constants.sandbox import SANDBOX_LIFETIME_SECONDS
from app.services.sandbox import lifecycle, pool as pool_module
from app.services.sandbox.pool import PooledSandbox, get_sandbox_pool


def _healthy_entry(sandbox_id: str = "sbx-1") -> PooledSandbox:
    sbx = AsyncMock()
    sbx.sandbox_id = sandbox_id
    sbx.set_timeout = AsyncMock()
    return PooledSandbox(sandbox=sbx, last_canary_ts="x")


def set_timeout_mock(entry: PooledSandbox) -> AsyncMock:
    return cast(AsyncMock, entry.sandbox.set_timeout)


def _seed(entry: PooledSandbox) -> str:
    user_id = f"u-{uuid.uuid4().hex}"
    get_sandbox_pool().put(user_id, entry)
    return user_id


def _patch_probes_healthy() -> tuple[Any, Any, Any]:
    return (
        patch.object(lifecycle, "_health_probe", AsyncMock(return_value=True)),
        patch.object(lifecycle, "_ensure_mounted", AsyncMock()),
        patch.object(lifecycle, "_verify_canary_or_die", AsyncMock(return_value=True)),
    )


async def _reuse(entry: PooledSandbox) -> tuple[str, PooledSandbox | None]:
    user_id = _seed(entry)
    try:
        return user_id, await lifecycle._reuse_cached_entry(user_id, {}, "gaia-coder")
    finally:
        get_sandbox_pool().evict(user_id)


async def test_set_timeout_refreshed_when_window_elapsed() -> None:
    entry = _healthy_entry()
    entry.timeout_refreshed_at = time.monotonic() - (SANDBOX_LIFETIME_SECONDS // 2 + 5)
    p1, p2, p3 = _patch_probes_healthy()
    with p1, p2, p3:
        _, result = await _reuse(entry)
    assert result is entry
    set_timeout_mock(entry).assert_awaited_once()
    assert entry.timeout_refreshed_at > time.monotonic() - 5, "refresh clock must advance"


async def test_set_timeout_skipped_when_recently_refreshed() -> None:
    entry = _healthy_entry()
    entry.timeout_refreshed_at = time.monotonic()  # just refreshed
    p1, p2, p3 = _patch_probes_healthy()
    with p1, p2, p3:
        _, result = await _reuse(entry)
    assert result is entry
    set_timeout_mock(entry).assert_not_awaited()  # no wasted round-trip in a rapid turn


async def test_unhealthy_cached_handle_is_evicted() -> None:
    entry = _healthy_entry()
    repo = AsyncMock()
    with (
        patch.object(lifecycle, "_health_probe", AsyncMock(return_value=False)),
        patch.object(AsyncSandbox, "get_info", AsyncMock(side_effect=NotFoundException("gone"))),
        patch.object(lifecycle, "e2b_sandbox_repository", repo),
    ):
        user_id = _seed(entry)
        result = await lifecycle._reuse_cached_entry(user_id, {}, "gaia-coder")
        assert result is None, "an unhealthy cached handle must not be reused"
        assert get_sandbox_pool().get(user_id) is None, "it must be evicted"
        set_timeout_mock(entry).assert_not_awaited()
        # Evicting in-memory is not enough — the database must also record the
        # sandbox as dead, or a stale doc lets _acquire_or_create resume a
        # sandbox_id that no longer exists (the 404-on-resume bug).
        repo.mark_dead.assert_awaited_once()


async def test_stale_canary_is_evicted() -> None:
    entry = _healthy_entry()
    repo = AsyncMock()
    verify = AsyncMock(return_value=False)
    with (
        patch.object(lifecycle, "_health_probe", AsyncMock(return_value=True)),
        patch.object(lifecycle, "_ensure_mounted", AsyncMock()),
        patch.object(lifecycle, "_verify_canary_or_die", verify),
        patch.object(lifecycle, "e2b_sandbox_repository", repo),
    ):
        user_id = _seed(entry)
        result = await lifecycle._reuse_cached_entry(user_id, {}, "gaia-coder")
        assert result is None, "a stale-canary (stale FS) sandbox must be recreated"
        assert get_sandbox_pool().get(user_id) is None
        repo.mark_dead.assert_awaited_once()
    verify.assert_awaited_once_with(user_id, entry)


async def test_a_cached_sandbox_on_the_default_template_is_dropped_for_a_flagged_user() -> None:
    entry = _healthy_entry()
    entry.template_id = "gaia-coder"
    recorded: dict[str, object] = {}
    with (
        patch.object(settings, "E2B_AGENT_LAB_TEMPLATE_ID", "gaia-coder-8gb"),
        patch.object(lifecycle, "_record", recorded.update),
        patch.object(lifecycle, "e2b_sandbox_repository", AsyncMock()),
    ):
        user_id = _seed(entry)
        assert await lifecycle._reuse_cached_entry(user_id, {}, "gaia-coder-8gb") is None
        assert get_sandbox_pool().get(user_id) is None
    assert recorded["cache_evicted"] == "template_upgrade"


async def test_returns_none_when_no_cached_entry() -> None:
    missing = f"u-{uuid.uuid4().hex}"
    get_sandbox_pool().evict(missing)
    assert await lifecycle._reuse_cached_entry(missing, {}, "gaia-coder") is None


def _control_plane(state: SandboxState) -> AbstractContextManager[AsyncMock]:
    """Patch E2B's control plane to report the sandbox in the given state."""
    return patch.object(
        AsyncSandbox, "get_info", AsyncMock(return_value=SimpleNamespace(state=state))
    )


@pytest.mark.regression
async def test_a_live_sandbox_that_misses_one_health_probe_is_kept() -> None:
    # A live sandbox misses the 4s /health probe about 1 in 60 times (measured
    # on E2B); killing on that miss recreated the sandbox, and the coding agent
    # running in it, every few minutes.
    entry = _healthy_entry()
    repo = AsyncMock()
    with (
        patch.object(lifecycle, "_health_probe", AsyncMock(side_effect=[False, True])),
        _control_plane(SandboxState.RUNNING),
        patch.object(lifecycle, "_ensure_mounted", AsyncMock()),
        patch.object(lifecycle, "_verify_canary_or_die", AsyncMock(return_value=True)),
        patch.object(lifecycle, "e2b_sandbox_repository", repo),
    ):
        _, result = await _reuse(entry)
    assert result is entry
    cast(AsyncMock, entry.sandbox.kill).assert_not_awaited()
    repo.mark_dead.assert_not_awaited()


async def test_a_running_sandbox_whose_health_endpoint_stays_silent_is_evicted() -> None:
    # E2B can report a sandbox running while its envd is wedged; every command
    # would then hang to its deadline, so a second, longer miss means dead.
    entry = _healthy_entry()
    repo = AsyncMock()
    with (
        patch.object(lifecycle, "_health_probe", AsyncMock(return_value=False)),
        _control_plane(SandboxState.RUNNING),
        patch.object(lifecycle, "e2b_sandbox_repository", repo),
    ):
        _, result = await _reuse(entry)
    assert result is None
    repo.mark_dead.assert_awaited_once()


@pytest.mark.regression
async def test_evicting_a_dead_cached_sandbox_marks_only_that_sandbox_dead() -> None:
    # Another process may already have replaced it; marking the user's record
    # dead wholesale abandoned that replacement and created a third sandbox.
    entry = _healthy_entry(sandbox_id="sbx-stale")
    repo = AsyncMock()
    with (
        patch.object(lifecycle, "_health_probe", AsyncMock(return_value=False)),
        patch.object(AsyncSandbox, "get_info", AsyncMock(side_effect=NotFoundException("gone"))),
        patch.object(lifecycle, "e2b_sandbox_repository", repo),
    ):
        await _reuse(entry)
    assert repo.mark_dead.await_args.kwargs["sandbox_id"] == "sbx-stale"


async def test_an_agent_lab_sandbox_refreshes_to_its_own_lifetime_on_its_own_window() -> None:
    # Refreshing a lab sandbox back to 1h would cut its 12h Pro lifetime short.
    lab_lifetime = 12 * 3600
    entry = _healthy_entry()
    entry.template_id = "gaia-coder-8gb"
    p1, p2, p3 = _patch_probes_healthy()
    with (
        p1,
        p2,
        p3,
        patch.object(settings, "E2B_AGENT_LAB_TEMPLATE_ID", "gaia-coder-8gb"),
        patch.object(settings, "E2B_AGENT_LAB_LIFETIME_SECONDS", lab_lifetime),
    ):
        entry.timeout_refreshed_at = time.monotonic() - (SANDBOX_LIFETIME_SECONDS + 5)
        await _reuse(entry)
        set_timeout_mock(entry).assert_not_awaited()
        entry.timeout_refreshed_at = time.monotonic() - (lab_lifetime // 2 + 5)
        await _reuse(entry)
    set_timeout_mock(entry).assert_awaited_once_with(lab_lifetime)


@pytest.mark.regression
async def test_a_paused_cached_sandbox_is_dropped_for_resume_never_killed() -> None:
    # Regression: PAUSED read as dead, so a sandbox paused by a failed renew
    # (or another replica) was killed instead of resumed.
    entry = _healthy_entry()
    repo = AsyncMock()
    recorded: dict[str, object] = {}
    with (
        patch.object(lifecycle, "_health_probe", AsyncMock(return_value=False)),
        _control_plane(SandboxState.PAUSED),
        patch.object(lifecycle, "e2b_sandbox_repository", repo),
        patch.object(lifecycle, "_record", recorded.update),
    ):
        user_id = _seed(entry)
        result = await lifecycle._reuse_cached_entry(user_id, {}, "gaia-coder")
        assert get_sandbox_pool().get(user_id) is None
    assert result is None
    assert recorded["cache_evicted"] == "paused"
    cast(AsyncMock, entry.sandbox.kill).assert_not_awaited()
    repo.mark_dead.assert_not_awaited()


@pytest.mark.regression
async def test_an_unreachable_control_plane_never_gets_a_live_sandbox_killed() -> None:
    # Regression: a transient E2B error from get_info escaped the liveness check
    # and failed the acquire while the user's lock was held.
    entry = _healthy_entry()
    repo = AsyncMock()
    with (
        patch.object(lifecycle, "_health_probe", AsyncMock(side_effect=[False, True])),
        patch.object(AsyncSandbox, "get_info", AsyncMock(side_effect=RuntimeError("e2b 502"))),
        patch.object(lifecycle, "_ensure_mounted", AsyncMock()),
        patch.object(lifecycle, "_verify_canary_or_die", AsyncMock(return_value=True)),
        patch.object(lifecycle, "e2b_sandbox_repository", repo),
    ):
        _, result = await _reuse(entry)
    assert result is entry
    repo.mark_dead.assert_not_awaited()


@pytest.mark.regression
async def test_a_dead_sandbox_is_dropped_even_when_the_control_plane_cannot_be_asked() -> None:
    # Regression: an unreachable control plane counted as alive, so a sandbox
    # failing both probes stayed in use and each request stalled on it.
    entry = _healthy_entry()
    repo = AsyncMock()
    with (
        patch.object(lifecycle, "_health_probe", AsyncMock(return_value=False)),
        patch.object(AsyncSandbox, "get_info", AsyncMock(side_effect=RuntimeError("e2b 502"))),
        patch.object(lifecycle, "e2b_sandbox_repository", repo),
    ):
        user_id, result = await _reuse(entry)
    assert result is None
    assert get_sandbox_pool().get(user_id) is None
    repo.mark_dead.assert_awaited_once()


@pytest.mark.regression
async def test_a_hung_control_plane_is_bounded_in_the_liveness_check() -> None:
    entry = _healthy_entry()

    with (
        patch.object(lifecycle, "_health_probe", AsyncMock(side_effect=[False, True])),
        patch.object(AsyncSandbox, "get_info", never),
        patch.object(lifecycle, "SANDBOX_CONNECT_TIMEOUT_SECONDS", 0.05),
        patch.object(lifecycle, "_ensure_mounted", AsyncMock()),
        patch.object(lifecycle, "_verify_canary_or_die", AsyncMock(return_value=True)),
        patch.object(lifecycle, "e2b_sandbox_repository", AsyncMock()),
    ):
        _, result = await asyncio.wait_for(_reuse(entry), timeout=2)
    assert result is entry


@pytest.mark.regression
def test_the_lab_lifetime_is_the_environments_setting() -> None:
    # Regression: a 12h constant made every agent-lab create fail on the dev E2B
    # team, which rejects any timeout over its 1h cap ("Timeout cannot be greater
    # than 1 hours"). The cap belongs to the team each environment's key is on.
    with (
        patch.object(settings, "E2B_AGENT_LAB_TEMPLATE_ID", "gaia-coder-8gb"),
        patch.object(settings, "E2B_AGENT_LAB_LIFETIME_SECONDS", 3600),
    ):
        assert pool_module.sandbox_lifetime_seconds("gaia-coder-8gb") == 3600


def _frozen_clock(now: float) -> AbstractContextManager[SimpleNamespace]:
    """Freeze only pool.py's monotonic clock, leaving the event loop's untouched."""
    return patch.object(pool_module, "time", SimpleNamespace(monotonic=lambda: now))


@pytest.mark.parametrize(
    ("elapsed", "refreshed"),
    [(1800, False), (1800.25, True), (1795, False)],
    ids=["exactly half", "just past an odd half", "between a third and a half"],
)
async def test_the_kill_timer_is_refreshed_only_once_half_its_lifetime_has_passed(
    elapsed: float, refreshed: bool
) -> None:
    # An odd lifetime separates the floored half (1800s) from the true half (1800.5s).
    entry = _healthy_entry()
    entry.template_id = "gaia-coder-8gb"
    entry.timeout_refreshed_at = 10_000.0
    with (
        patch.object(settings, "E2B_AGENT_LAB_TEMPLATE_ID", "gaia-coder-8gb"),
        patch.object(settings, "E2B_AGENT_LAB_LIFETIME_SECONDS", 3601),
        _frozen_clock(10_000.0 + elapsed),
    ):
        assert await pool_module.refresh_sandbox_timeout(entry) is refreshed
    assert set_timeout_mock(entry).await_count == int(refreshed)


async def test_a_failed_kill_timer_refresh_is_logged_and_retried_on_the_next_call() -> None:
    entry = _healthy_entry()
    set_timeout_mock(entry).side_effect = RuntimeError("e2b 502")
    entry.timeout_refreshed_at = 10_000.0
    async with captured_wide_event() as event:
        with _frozen_clock(10_000.0 + SANDBOX_LIFETIME_SECONDS):
            assert await pool_module.refresh_sandbox_timeout(entry) is False
    assert entry.timeout_refreshed_at == 10_000.0
    assert event["warnings"] == [
        {
            "msg": f"{LogTag.SANDBOX} timeout refresh failed",
            "error": "e2b 502",
            "error_type": "RuntimeError",
        }
    ]


async def test_ephemeral_cached_entry_skips_ensure_mounted_on_reuse() -> None:
    # Regression: _ensure_mounted ran mountpoint -q and re-ran mount_juicefs.sh
    # on every cached acquire of an ephemeral sandbox (93s hang in dev, ~2s per
    # call on ephemeral fallback).
    entry = _healthy_entry()
    entry.ephemeral_workspace = True
    ensure = AsyncMock()
    with (
        patch.object(lifecycle, "_health_probe", AsyncMock(return_value=True)),
        patch.object(lifecycle, "_ensure_mounted", ensure),
        patch.object(lifecycle, "_verify_canary_or_die", AsyncMock(return_value=True)),
    ):
        _, result = await _reuse(entry)
    assert result is entry
    ensure.assert_not_awaited()


async def test_cached_entry_marks_ephemeral_when_ensure_mounted_falls_back() -> None:
    entry = _healthy_entry()
    ensure = AsyncMock(return_value=False)
    with (
        patch.object(lifecycle, "_health_probe", AsyncMock(return_value=True)),
        patch.object(lifecycle, "_ensure_mounted", ensure),
        patch.object(lifecycle, "_verify_canary_or_die", AsyncMock(return_value=True)),
    ):
        _, result = await _reuse(entry)
    assert result is entry
    assert entry.ephemeral_workspace is True
    ensure.assert_awaited_once()


async def test_recently_verified_cached_entry_skips_redundant_probes() -> None:
    entry = _healthy_entry()
    entry.timeout_refreshed_at = time.monotonic()
    entry.last_verified_at = time.monotonic()
    probe = AsyncMock(return_value=True)
    ensure = AsyncMock(return_value=True)
    verify = AsyncMock(return_value=True)
    with (
        patch.object(lifecycle, "_health_probe", probe),
        patch.object(lifecycle, "_ensure_mounted", ensure),
        patch.object(lifecycle, "_verify_canary_or_die", verify),
    ):
        _, result = await _reuse(entry)
    assert result is entry
    probe.assert_not_awaited()
    ensure.assert_not_awaited()
    verify.assert_not_awaited()


async def test_expired_verification_window_re_runs_probes() -> None:
    entry = _healthy_entry()
    entry.timeout_refreshed_at = time.monotonic()
    entry.last_verified_at = time.monotonic() - (lifecycle.WARM_SANDBOX_VERIFY_WINDOW_SECONDS + 5)
    probe = AsyncMock(return_value=True)
    ensure = AsyncMock(return_value=True)
    verify = AsyncMock(return_value=True)
    with (
        patch.object(lifecycle, "_health_probe", probe),
        patch.object(lifecycle, "_ensure_mounted", ensure),
        patch.object(lifecycle, "_verify_canary_or_die", verify),
    ):
        _, result = await _reuse(entry)
    assert result is entry
    probe.assert_awaited_once()
    ensure.assert_awaited_once()
    verify.assert_awaited_once()
