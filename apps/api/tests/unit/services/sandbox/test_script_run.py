"""script_run: an app's foreground script in a sandbox of its own, with code mode's client armed."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from e2b import AsyncSandbox, CommandExitException, TimeoutException
from prometheus_client import REGISTRY
import pytest

from app.config.settings import settings
from app.constants.connected_apps import CONNECTED_APP_RUN_CODE_FEATURE_KEY
from app.constants.sandbox import (
    BASH_DEFAULT_TIMEOUT_SECONDS,
    BASH_MAX_COMMAND_LENGTH,
    EPHEMERAL_SANDBOX_GRACE_SECONDS,
)
from app.services.sandbox import lifecycle
from app.services.sandbox.execute_client import APP_RUN_LAYOUT
from app.services.sandbox.execute_token import AppRun, SandboxExecuteClaims, verify_sandbox_token
from app.services.sandbox.script_run import (
    CodeModeDisabledError,
    InvalidScriptError,
    ScriptExited,
    ScriptTimedOut,
    run_script,
)
from app.utils.output_limiter import DEFAULT_HEAD_BYTES, DEFAULT_TAIL_BYTES
from tests.helpers import FAKE_SANDBOX_ID, acquire_yielding, fake_sandbox

MODULE = "app.services.sandbox.script_run"
USER_ID = "u1"
EXIT_CODE_METRIC = "tool_bash_exit_code_total"
GRANT_ID = "grant-claude"


def _exit_code_count(bucket: str) -> float:
    return REGISTRY.get_sample_value(EXIT_CODE_METRIC, {"exit_code": bucket}) or 0.0


@pytest.fixture
def code_mode_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SANDBOX_EXECUTE_TOKEN_SECRET", "s" * 48)
    monkeypatch.setattr(
        settings, "SANDBOX_EXECUTE_CALLBACK_URL", "https://api.test/sandbox/execute"
    )
    monkeypatch.setattr(f"{MODULE}.is_code_mode_enabled", AsyncMock(return_value=True))


async def _run(
    run: AsyncMock, *, script: str = "python job.py"
) -> tuple[object, AsyncMock, MagicMock]:
    sbx = fake_sandbox(run)
    acquire = acquire_yielding(sbx)
    with patch(f"{MODULE}.acquire_ephemeral_sandbox", new=acquire):
        result = await run_script(user_id=USER_ID, script=script, run_id="run-1", grant_id=GRANT_ID)
    return result, sbx, acquire


@pytest.mark.unit
@pytest.mark.usefixtures("code_mode_on")
class TestRunScript:
    async def test_the_scripts_token_carries_only_the_apps_grant(self) -> None:
        run = AsyncMock(return_value=SimpleNamespace(exit_code=0, stdout="ok", stderr=""))
        await _run(run)
        claims = verify_sandbox_token(
            run.await_args.kwargs["envs"]["GAIA_EXECUTE_TOKEN"], SandboxExecuteClaims
        )
        assert claims.effect is None
        assert claims.app == AppRun(grant_id=GRANT_ID)
        assert claims.user_id == USER_ID
        assert claims.run_id == "run-1"
        assert claims.stream_id is None
        assert claims.sandbox_id == FAKE_SANDBOX_ID
        assert claims.scoped_tool_names is None

    async def test_the_script_runs_in_a_sandbox_of_its_own_with_nothing_under_workspace(
        self,
    ) -> None:
        run = AsyncMock(return_value=SimpleNamespace(exit_code=0, stdout="ok", stderr=""))
        result, sbx, acquire = await _run(run)
        acquire.assert_called_once_with(
            USER_ID, lifetime_seconds=BASH_DEFAULT_TIMEOUT_SECONDS + EPHEMERAL_SANDBOX_GRACE_SECONDS
        )
        written = [call.args[0] for call in sbx.files.write.await_args_list]
        assert written[0] == f"{APP_RUN_LAYOUT.client_dir}/gaia.py"
        assert not any(path.startswith("/workspace") for path in written)
        assert run.await_args.args == ("python job.py",)
        assert run.await_args.kwargs["cwd"] == APP_RUN_LAYOUT.workdir
        assert run.await_args.kwargs["envs"]["PYTHONPATH"] == APP_RUN_LAYOUT.client_dir
        assert run.await_args.kwargs["timeout"] == BASH_DEFAULT_TIMEOUT_SECONDS
        assert result == ScriptExited(
            exit_code=0,
            stdout="ok",
            stderr="",
            truncated=False,
            log_path=f"{APP_RUN_LAYOUT.runs_dir}/run-1.log",
        )

    async def test_a_non_zero_exit_is_a_result(self) -> None:
        run = AsyncMock(
            side_effect=CommandExitException(stdout="part", stderr="boom", exit_code=2, error=None)
        )
        result, _, _ = await _run(run)
        assert isinstance(result, ScriptExited)
        assert (result.exit_code, result.stdout, result.stderr) == (2, "part", "boom")

    @pytest.mark.parametrize("error", [TimeoutException("deadline"), TimeoutError()])
    async def test_a_script_past_its_deadline_times_out_and_the_sandbox_sees_it(
        self, error: Exception
    ) -> None:
        result, _, acquire = await _run(AsyncMock(side_effect=error))
        assert result == ScriptTimedOut(timeout_seconds=BASH_DEFAULT_TIMEOUT_SECONDS)
        assert acquire.return_value.__aexit__.await_args.args[0] is not None

    async def test_a_timed_out_scripts_sandbox_is_still_removed(self) -> None:
        sbx = fake_sandbox(AsyncMock(side_effect=TimeoutException("deadline")))
        with (
            patch.object(lifecycle, "use_local_sandbox", AsyncMock(return_value=False)),
            patch.object(lifecycle, "_resolved_e2b_api_key", AsyncMock(return_value="key")),
            patch.object(settings, "E2B_TEMPLATE_ID", "tmpl"),
            patch.object(AsyncSandbox, "create", AsyncMock(return_value=sbx)),
            patch.object(lifecycle, "enforce_rate_limit", AsyncMock(return_value={})),
            patch.object(lifecycle, "enforce_cost_budget", AsyncMock()),
        ):
            result = await run_script(
                user_id=USER_ID, script="sleep 999", run_id="run-1", grant_id=GRANT_ID
            )
        assert result == ScriptTimedOut(timeout_seconds=BASH_DEFAULT_TIMEOUT_SECONDS)
        sbx.kill.assert_awaited_once()

    async def test_long_output_comes_back_capped_and_the_log_keeps_all_of_it(self) -> None:
        stdout = "x" * 2 * (DEFAULT_HEAD_BYTES + DEFAULT_TAIL_BYTES)
        run = AsyncMock(return_value=SimpleNamespace(exit_code=0, stdout=stdout, stderr="e"))
        result, sbx, _ = await _run(run)
        assert isinstance(result, ScriptExited)
        assert result.truncated is True
        assert "bytes truncated" in result.stdout
        assert len(result.stdout) < len(stdout)
        assert result.stderr == "e"
        log_path, body = sbx.files.write.await_args_list[-1].args
        assert log_path == result.log_path
        assert body == stdout + "\n---STDERR---\ne"

    @pytest.mark.parametrize(
        ("script", "reason"),
        [
            ("", "command cannot be empty"),
            ("   ", "command cannot be empty"),
            (
                "x" * (BASH_MAX_COMMAND_LENGTH + 1),
                f"command exceeds {BASH_MAX_COMMAND_LENGTH} characters",
            ),
        ],
        ids=["empty", "blank", "long"],
    )
    async def test_a_script_past_the_limits_runs_nothing(self, script: str, reason: str) -> None:
        acquire = acquire_yielding(fake_sandbox(AsyncMock()))
        with (
            patch(f"{MODULE}.acquire_ephemeral_sandbox", new=acquire),
            pytest.raises(InvalidScriptError) as refused,
        ):
            await run_script(
                user_id=USER_ID,
                script=script,
                run_id="run-1",
                grant_id=GRANT_ID,
            )
        acquire.assert_not_called()
        assert refused.value.status_code == 422
        assert refused.value.why == reason
        assert reason in refused.value.message
        assert str(BASH_MAX_COMMAND_LENGTH) in refused.value.fix

    async def test_a_script_that_runs_is_charged_to_the_users_run_code_quota(self) -> None:
        run = AsyncMock(return_value=SimpleNamespace(exit_code=0, stdout="ok", stderr=""))
        with patch(f"{MODULE}.enforce_tiered_limit", new=AsyncMock()) as charge:
            await _run(run)
        charge.assert_awaited_once_with(USER_ID, CONNECTED_APP_RUN_CODE_FEATURE_KEY)

    async def test_a_refused_script_is_not_charged(self) -> None:
        with (
            patch(f"{MODULE}.enforce_tiered_limit", new=AsyncMock()) as charge,
            pytest.raises(InvalidScriptError),
        ):
            await _run(AsyncMock(), script="   ")
        charge.assert_not_awaited()

    async def test_a_failed_log_write_still_returns_the_scripts_output(self) -> None:
        log_path = f"{APP_RUN_LAYOUT.runs_dir}/run-1.log"

        async def write(path: str, _body: str) -> None:
            if path == log_path:
                raise OSError("disk full")

        run = AsyncMock(return_value=SimpleNamespace(exit_code=0, stdout="ok", stderr=""))
        sbx = fake_sandbox(run)
        sbx.files.write.side_effect = write
        with patch(f"{MODULE}.acquire_ephemeral_sandbox", new=acquire_yielding(sbx)):
            result = await run_script(
                user_id=USER_ID,
                script="python job.py",
                run_id="run-1",
                grant_id=GRANT_ID,
            )
        assert result == ScriptExited(
            exit_code=0, stdout="ok", stderr="", truncated=False, log_path=log_path
        )


@pytest.mark.unit
@pytest.mark.usefixtures("code_mode_on")
class TestExitCodeMetric:
    @pytest.mark.parametrize(
        ("exit_code", "bucket"),
        [
            (0, "0"),
            (1, "1-126"),
            (126, "1-126"),
            (127, "127"),
            (128, "128-254"),
            (254, "128-254"),
            (255, "255"),
            (256, "255"),
            (-1, "255"),
            (None, "255"),
        ],
    )
    async def test_each_exit_is_counted_once_in_its_shell_bucket(
        self, exit_code: int | None, bucket: str
    ) -> None:
        before = _exit_code_count(bucket)
        await _run(
            AsyncMock(return_value=SimpleNamespace(exit_code=exit_code, stdout="", stderr=""))
        )
        assert _exit_code_count(bucket) == before + 1

    async def test_a_script_past_its_deadline_is_counted_as_a_timeout(self) -> None:
        before = _exit_code_count("timeout")
        await _run(AsyncMock(side_effect=TimeoutException("deadline")))
        assert _exit_code_count("timeout") == before + 1

    async def test_a_cancelled_script_is_counted_as_a_timeout_and_stays_cancelled(self) -> None:
        before = _exit_code_count("timeout")
        with pytest.raises(asyncio.CancelledError):
            await _run(AsyncMock(side_effect=asyncio.CancelledError()))
        assert _exit_code_count("timeout") == before + 1

    async def test_a_sandbox_fault_is_counted_as_catch_all_and_raised(self) -> None:
        before_catch_all = _exit_code_count("255")
        before_timeout = _exit_code_count("timeout")
        with pytest.raises(RuntimeError, match="sandbox gone"):
            await _run(AsyncMock(side_effect=RuntimeError("sandbox gone")))
        assert _exit_code_count("255") == before_catch_all + 1
        assert _exit_code_count("timeout") == before_timeout


@pytest.mark.unit
class TestCodeModeOff:
    async def _refused(self) -> CodeModeDisabledError:
        acquire = acquire_yielding(fake_sandbox(AsyncMock()))
        with (
            patch(f"{MODULE}.acquire_ephemeral_sandbox", new=acquire),
            pytest.raises(CodeModeDisabledError) as refused,
        ):
            await run_script(
                user_id=USER_ID,
                script="python job.py",
                run_id="run-1",
                grant_id=GRANT_ID,
            )
        acquire.assert_not_called()
        return refused.value

    @pytest.mark.parametrize(
        "unset", ["SANDBOX_EXECUTE_TOKEN_SECRET", "SANDBOX_EXECUTE_CALLBACK_URL"]
    )
    async def test_an_unconfigured_api_refuses_and_names_both_settings(
        self, monkeypatch: pytest.MonkeyPatch, unset: str
    ) -> None:
        monkeypatch.setattr(settings, "SANDBOX_EXECUTE_TOKEN_SECRET", "s" * 48)
        monkeypatch.setattr(settings, "SANDBOX_EXECUTE_CALLBACK_URL", "https://api.test/x")
        monkeypatch.setattr(settings, unset, None)
        refused = await self._refused()
        assert refused.status_code == 503
        assert unset in refused.why
        assert "SANDBOX_EXECUTE_TOKEN_SECRET" in refused.fix
        assert "SANDBOX_EXECUTE_CALLBACK_URL" in refused.fix

    async def test_a_user_without_the_flag_is_refused(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "SANDBOX_EXECUTE_TOKEN_SECRET", "s" * 48)
        monkeypatch.setattr(settings, "SANDBOX_EXECUTE_CALLBACK_URL", "https://api.test/x")
        flag = AsyncMock(return_value=False)
        monkeypatch.setattr(f"{MODULE}.is_code_mode_enabled", flag)
        refused = await self._refused()
        flag.assert_awaited_once_with(USER_ID)
        assert refused.status_code == 403
        assert "CODE_MODE" in refused.why
        assert "CODE_MODE" in refused.fix
