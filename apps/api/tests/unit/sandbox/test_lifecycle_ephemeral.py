"""acquire_ephemeral_sandbox: a new sandbox per call, charged as a creation, removed on exit.

The real lifecycle runs against a fake E2B provider (AsyncSandbox.create) and a fake
local container; the live-daemon proof of the local backend is in
tests/integration/real/test_local_sandbox_docker.py.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from operator import attrgetter
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
import uuid

from e2b import AsyncSandbox
import pytest
from tests.helpers import captured_wide_event, last_await

from app.api.v1.middleware.tiered_rate_limiter import (
    CostBudgetExceededException,
    RateLimitExceededException,
)
from app.config.settings import settings
from app.services.sandbox import lifecycle
from app.services.sandbox.errors import SandboxAcquisitionError, SandboxRateLimitError
from app.services.sandbox.local_sandbox import EphemeralDockerSandbox
from app.services.storage.metrics import FsOps, flush_fs_metrics

TEMPLATE_ID = "tmpl-default"
LIFETIME = 420


def _uid() -> str:
    return f"u-{uuid.uuid4().hex}"


class _CreationLimiter:
    """The tiered limiter's contract for one feature: count each charge, refuse past the limit."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.charges: list[tuple[str, str]] = []

    async def __call__(self, user_id: str, feature_key: str) -> dict[str, object]:
        if len(self.charges) >= self.limit:
            raise RateLimitExceededException(
                feature_key, reset_time=datetime(2026, 12, 9, tzinfo=UTC)
            )
        self.charges.append((user_id, feature_key))
        return {}


def _fake_e2b_sandbox() -> MagicMock:
    sbx = MagicMock()
    sbx.sandbox_id = f"sbx-{uuid.uuid4().hex[:6]}"
    sbx.kill = AsyncMock(return_value=True)
    return sbx


@contextmanager
def _hosted(
    limiter: _CreationLimiter, budget: AsyncMock | None = None
) -> Generator[tuple[AsyncMock, AsyncMock, MagicMock]]:
    """Run in the hosted posture, where an E2B key resolves; yield (create, budget, repository)."""
    budget = budget or AsyncMock()
    create = AsyncMock(side_effect=lambda **_: _fake_e2b_sandbox())
    with (
        patch.object(settings, "E2B_TEMPLATE_ID", TEMPLATE_ID),
        patch.object(AsyncSandbox, "create", create),
        patch.object(lifecycle, "enforce_rate_limit", limiter),
        patch.object(lifecycle, "enforce_cost_budget", budget),
        patch.object(lifecycle, "e2b_sandbox_repository", MagicMock()) as repository,
    ):
        yield create, budget, repository


async def test_each_acquire_creates_a_new_unmounted_sandbox_and_charges_one_creation() -> None:
    uid = _uid()
    limiter = _CreationLimiter(limit=10)
    with _hosted(limiter) as (create, budget, repository):
        async with lifecycle.acquire_ephemeral_sandbox(uid, lifetime_seconds=LIFETIME) as first:
            pass
        async with lifecycle.acquire_ephemeral_sandbox(uid, lifetime_seconds=LIFETIME) as second:
            pass

    assert first is not second
    assert limiter.charges == [(uid, lifecycle.SANDBOX_CREATION_FEATURE_KEY)] * 2
    assert budget.await_count == 2
    budget.assert_awaited_with(uid, lifecycle.SANDBOX_CREATION_FEATURE_KEY)
    assert create.await_count == 2
    kwargs = last_await(create).kwargs
    assert (kwargs["template"], kwargs["timeout"]) == (TEMPLATE_ID, LIFETIME)
    assert kwargs["metadata"] == {"user_id": uid, "ephemeral": "true"}
    assert repository.mock_calls == []
    for made in (first, second):
        assert isinstance(made, MagicMock)
        made.commands.run.assert_not_called()  # no mount script: nothing of the user's is attached
        made.kill.assert_awaited_once()


async def test_the_create_is_timed_and_recorded_on_the_wide_event() -> None:
    flush_fs_metrics()
    with _hosted(_CreationLimiter(limit=10)):
        async with captured_wide_event() as event:
            async with lifecycle.acquire_ephemeral_sandbox(
                _uid(), lifetime_seconds=LIFETIME
            ) as sbx:
                pass

    assert event["sandbox"] == {
        "operation": "acquire_ephemeral",
        "source": "create",
        "created": True,
        "sandbox_id": sbx.sandbox_id,
    }
    assert flush_fs_metrics()[FsOps.SBX_CREATE]["count"] == 1


async def test_without_a_user_it_refuses_before_any_creation() -> None:
    limiter = _CreationLimiter(limit=10)
    with _hosted(limiter) as (create, budget, _):
        with pytest.raises(SandboxAcquisitionError, match="^user_id is required$"):
            async with lifecycle.acquire_ephemeral_sandbox("", lifetime_seconds=LIFETIME):
                pytest.fail("a refused create must not yield a sandbox")

    assert limiter.charges == []
    budget.assert_not_awaited()
    create.assert_not_awaited()


async def test_a_hosted_api_with_no_template_refuses_and_names_the_setting() -> None:
    with _hosted(_CreationLimiter(limit=10)) as (create, _, _):
        with (
            patch.object(settings, "E2B_TEMPLATE_ID", None),
            pytest.raises(SandboxAcquisitionError, match="^E2B_TEMPLATE_ID is not configured$"),
        ):
            async with lifecycle.acquire_ephemeral_sandbox(_uid(), lifetime_seconds=LIFETIME):
                pytest.fail("a refused create must not yield a sandbox")

    create.assert_not_awaited()


async def test_past_the_creation_limit_it_refuses_and_creates_nothing() -> None:
    uid = _uid()
    limiter = _CreationLimiter(limit=1)
    with _hosted(limiter) as (create, _, _):
        async with lifecycle.acquire_ephemeral_sandbox(uid, lifetime_seconds=LIFETIME):
            pass
        with pytest.raises(SandboxRateLimitError, match="sandbox creation limit reached"):
            async with lifecycle.acquire_ephemeral_sandbox(uid, lifetime_seconds=LIFETIME):
                pytest.fail("a refused create must not yield a sandbox")

    assert create.await_count == 1


async def test_a_spent_cost_budget_refuses_before_any_creation_is_charged() -> None:
    limiter = _CreationLimiter(limit=10)
    spent = CostBudgetExceededException(lifecycle.SANDBOX_CREATION_FEATURE_KEY)
    with _hosted(limiter, AsyncMock(side_effect=spent)) as (create, _, _):
        with pytest.raises(CostBudgetExceededException):
            async with lifecycle.acquire_ephemeral_sandbox(_uid(), lifetime_seconds=LIFETIME):
                pytest.fail("a refused create must not yield a sandbox")

    assert limiter.charges == []
    create.assert_not_awaited()


async def test_the_sandbox_is_removed_when_the_work_in_it_raises() -> None:
    with _hosted(_CreationLimiter(limit=10)):
        with pytest.raises(TimeoutError):
            async with lifecycle.acquire_ephemeral_sandbox(
                _uid(), lifetime_seconds=LIFETIME
            ) as sbx:
                raise TimeoutError

    attrgetter("kill")(sbx).assert_awaited_once()  # the sandbox here is a mock


async def test_a_failed_removal_is_logged_and_never_replaces_the_works_outcome() -> None:
    with _hosted(_CreationLimiter(limit=10)), patch.object(lifecycle, "log") as log:
        async with lifecycle.acquire_ephemeral_sandbox(_uid(), lifetime_seconds=LIFETIME) as sbx:
            assert isinstance(sbx, MagicMock)
            sbx.kill.side_effect = ConnectionError("e2b unreachable")

    log.error.assert_called_once()
    assert log.error.call_args.kwargs["sandbox_id"] == sbx.sandbox_id


async def test_self_host_starts_a_bare_container_charged_the_same_way_and_removes_it() -> None:
    uid = _uid()
    limiter = _CreationLimiter(limit=10)
    started: list[Any] = []

    async def ensure_started(self: EphemeralDockerSandbox) -> bool:
        started.append(self)
        return True

    flush_fs_metrics()
    with (
        patch.object(lifecycle, "use_local_sandbox", AsyncMock(return_value=True)),
        patch.object(lifecycle, "enforce_rate_limit", limiter),
        patch.object(lifecycle, "enforce_cost_budget", AsyncMock()),
        patch.object(EphemeralDockerSandbox, "ensure_started", ensure_started),
        patch.object(EphemeralDockerSandbox, "kill", AsyncMock(return_value=True)) as kill,
    ):
        async with lifecycle.acquire_ephemeral_sandbox(uid, lifetime_seconds=LIFETIME) as sbx:
            assert isinstance(sbx, EphemeralDockerSandbox)

    assert started == [sbx]
    assert sbx.user_id == uid
    assert sbx._sleep_for() == str(LIFETIME)
    assert flush_fs_metrics()[FsOps.SBX_CREATE]["count"] == 1
    assert sbx.container_name.startswith("gaia-run-sandbox-")
    assert limiter.charges == [(uid, lifecycle.SANDBOX_CREATION_FEATURE_KEY)]
    kill.assert_awaited_once()
