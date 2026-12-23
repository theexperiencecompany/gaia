"""Agent-lab idle pause: a lab sandbox stays up only while a watched run is within the cap.

Split from test_lifecycle_pause because it needs the agent_lab package; the
pause mechanics it builds on are covered there.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from tests.factories import make_run_listener
from tests.unit.sandbox.test_lifecycle_pause import (
    LAB_TEMPLATE,
    _fire_idle_timer,
    _idle_timer_world,
    _record,
)

from app.config.settings import settings
from app.models.task_models import TaskTriggerDocument
from app.services.sandbox.pool import PooledSandbox


class TestLabIdlePause:
    """An agent-lab sandbox skips the idle pause only while a watched run is within the cap."""

    async def _fire(
        self, listeners: list[TaskTriggerDocument], *, flag_on: bool = True
    ) -> AsyncMock:
        sbx = AsyncMock()
        entry = PooledSandbox(sandbox=sbx, last_canary_ts="x", template_id=LAB_TEMPLATE)
        with (
            _idle_timer_world(entry, _record(template_id=LAB_TEMPLATE), listeners=listeners) as (
                user_id,
                _repo,
            ),
            patch.object(settings, "ENABLE_AGENT_LAB", flag_on),
        ):
            await _fire_idle_timer(entry, user_id)
        return sbx

    async def test_a_live_run_keeps_the_sandbox_from_pausing(self) -> None:
        sbx = await self._fire([make_run_listener(1)])
        sbx.pause.assert_not_awaited()

    async def test_a_live_run_stays_up_when_the_flag_reads_off(self) -> None:
        # The flag reads off whenever PostHog is unreachable, and
        # that paused sandboxes with a coding agent working inside.
        sbx = await self._fire([make_run_listener(1)], flag_on=False)
        sbx.pause.assert_not_awaited()

    async def test_no_live_run_means_it_is_idle_paused(self) -> None:
        # Every flagged user skipped the idle pause, so a sandbox
        # with nothing running billed until E2B's lifetime cap killed it.
        sbx = await self._fire([])
        sbx.pause.assert_awaited_once()

    async def test_a_run_past_the_cap_no_longer_keeps_it_awake(self) -> None:
        sbx = await self._fire([make_run_listener(13)])
        sbx.pause.assert_awaited_once()
