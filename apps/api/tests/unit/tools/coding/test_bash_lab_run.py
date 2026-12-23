"""bash task_id: seed-then-run agent-lab launches on the existing bash tool.

Mocked-sandbox tests pin the wiring (gate order, seed-before-command, env
merge, the task's run listener, loud errors that run nothing). The fake-sandbox
test runs the REAL seed through local bash (proves it executes and stages
files) with an in-memory tasks double — but it stops at _setup_lab_run: the
fake harness implements only the seed's call shape (cmd + timeout), not the
foreground/background streaming kwargs, so full-tool execution stays mocked.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.runnables import RunnableConfig
import pytest
from tests.helpers import acquire_yielding, fake_sandbox, last_await

from app.agents.tools.coding.bash_tool import bash
from app.services.agent_lab import lab_runs
from app.services.agent_lab.lab_runs import LabAccess

# A real ObjectId: analytics refuses anything that is not a GAIA user id.
USER_ID = "507f1f77bcf86cd799439011"

MODULE = "app.agents.tools.coding.bash_tool"
SCRIPT_RUN = "app.services.sandbox.script_run"
LAB_RUNS = "app.services.agent_lab.lab_runs"
CONFIG = RunnableConfig(configurable={"user_id": USER_ID, "stream_id": "s1"})
SESSION_CONFIG = RunnableConfig(configurable={"user_id": USER_ID, "conversation_id": "conv1"})
EVENTS_URL = "https://gaia.test/api/v1/lab/events"
LOCAL_EVENTS_URL = "http://host.docker.internal:3000/api/v1/lab/events"
SECRET = "unit-test-secret-0123456789abcdef0123456789abcdef"


def _ok(stdout: str = "ok") -> SimpleNamespace:
    return SimpleNamespace(exit_code=0, stdout=stdout, stderr="")


@pytest.mark.unit
class TestLabGate:
    async def test_a_task_that_is_not_theirs_rejects_loud(self) -> None:
        sbx = fake_sandbox()
        tasks = AsyncMock()
        tasks.get = AsyncMock(return_value=None)
        with (
            patch(f"{MODULE}.acquire_sandbox", new=acquire_yielding(sbx)),
            patch(f"{SCRIPT_RUN}.sandbox_execute_enabled", return_value=False),
            patch(f"{LAB_RUNS}.is_agent_lab_enabled", new=AsyncMock(return_value=True)),
            patch(f"{LAB_RUNS}.is_paid", new=AsyncMock(return_value=True)),
            patch(f"{MODULE}.task_repository", new=tasks),
        ):
            out = await bash.ainvoke(
                {"command": "echo hi", "task_id": "not-theirs"},
                config=CONFIG,
            )
        assert out == "Error: task not-theirs not found, ran nothing"
        tasks.get.assert_awaited_once_with("not-theirs", user_id=USER_ID)
        assert sbx.commands.run.await_count == 0


@pytest.mark.unit
class TestFailedLaunchUnsubscribes:
    async def test_a_background_start_failure_is_a_command_error_not_a_sandbox_crash(
        self,
    ) -> None:
        # it raised through acquire_sandbox, so the sandbox was
        # health-checked as if it had died and the tool logged a crash.
        sbx = fake_sandbox(
            AsyncMock(side_effect=[SimpleNamespace(exit_code=0, stdout="", stderr="no shell")])
        )
        acquire = acquire_yielding(sbx)
        error_log = MagicMock()
        with (
            patch(f"{MODULE}.acquire_sandbox", new=acquire),
            patch(f"{SCRIPT_RUN}.sandbox_execute_enabled", return_value=False),
            patch(f"{MODULE}.log.error", error_log),
        ):
            out = await bash.ainvoke({"command": "sleep 60", "background": True}, config=CONFIG)
        assert out == "Error: failed to start background command (stderr: no shell)"
        exc_type = last_await(acquire.return_value.__aexit__).args[0]
        assert exc_type is None, "the start failure reached the sandbox's crash handling"
        error_log.assert_not_called()


@pytest.mark.unit
class TestLabRuns:
    async def test_lab_access_checks_the_plan_and_the_flag_for_that_user(self) -> None:
        paid = AsyncMock(return_value=True)
        flag = AsyncMock(return_value=True)
        with (
            patch(f"{LAB_RUNS}.is_paid", new=paid),
            patch(f"{LAB_RUNS}.is_agent_lab_enabled", new=flag),
        ):
            access = await lab_runs.lab_access(USER_ID)
        assert access == LabAccess.ALLOWED
        paid.assert_awaited_once_with(USER_ID)
        flag.assert_awaited_once_with(USER_ID)
