"""script_run: a foreground script in a sandbox, with code mode's client armed."""

from __future__ import annotations

import asyncio
import contextlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from e2b import AsyncSandbox, CommandExitException, TimeoutException
from prometheus_client import REGISTRY
import pytest

from app.agents.workspace.paths import WORKSPACE_ROOT, runs_log_dir
from app.config.settings import settings
from app.constants.connected_apps import CONNECTED_APP_RUN_CODE_FEATURE_KEY
from app.constants.execute import SANDBOX_CLIENT_DIR
from app.constants.sandbox import (
    BASH_DEFAULT_TIMEOUT_SECONDS,
    BASH_MAX_COMMAND_LENGTH,
    EPHEMERAL_SANDBOX_GRACE_SECONDS,
)
from app.models.execute_models import AllowedEffect
from app.services.sandbox import lifecycle
from app.services.sandbox.execute_client import APP_RUN_LAYOUT, WORKSPACE_LAYOUT
from app.services.sandbox.execute_token import (
    AppRun,
    ExecuteGrant,
    SandboxExecuteClaims,
    verify_sandbox_token,
)
from app.services.sandbox.script_run import (
    CodeModeDisabledError,
    InvalidScriptError,
    ScriptCommand,
    ScriptExited,
    ScriptResult,
    ScriptTimedOut,
    ScriptTimeoutError,
    arm_code_mode,
    code_mode_refusal,
    run_foreground,
    run_script,
    script_refusal,
)
from app.utils.errors import AppError
from app.utils.output_limiter import DEFAULT_HEAD_BYTES, DEFAULT_TAIL_BYTES
from tests.helpers import FAKE_SANDBOX_ID, acquire_yielding, fake_sandbox, last_await

MODULE = "app.services.sandbox.script_run"
USER_ID = "u1"
EXIT_CODE_METRIC = "tool_bash_exit_code_total"
GRANT_ID = "grant-claude"
COMMAND = ScriptCommand(
    run_id="run-1",
    script="python job.py",
    cwd=WORKSPACE_ROOT,
    timeout_seconds=BASH_DEFAULT_TIMEOUT_SECONDS,
)


def _exit_code_count(bucket: str) -> float:
    return REGISTRY.get_sample_value(EXIT_CODE_METRIC, {"exit_code": bucket}) or 0.0


@pytest.fixture
def code_mode_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SANDBOX_EXECUTE_TOKEN_SECRET", "s" * 48)
    monkeypatch.setattr(
        settings, "SANDBOX_EXECUTE_CALLBACK_URL", "https://api.test/sandbox/execute"
    )
    monkeypatch.setattr(f"{MODULE}.is_code_mode_enabled", AsyncMock(return_value=True))


async def _run(run: AsyncMock) -> tuple[ScriptExited, AsyncMock]:
    sbx = fake_sandbox(run)
    return await run_foreground(sbx, COMMAND, {"GAIA_X": "1"}, layout=WORKSPACE_LAYOUT), sbx


@pytest.mark.unit
class TestRunForeground:
    async def test_the_script_runs_where_and_as_long_as_its_command_says(self) -> None:
        run = AsyncMock(return_value=SimpleNamespace(exit_code=0, stdout="ok", stderr=""))
        result, _ = await _run(run)
        assert last_await(run).args == ("python job.py",)
        assert last_await(run).kwargs["cwd"] == WORKSPACE_ROOT
        assert last_await(run).kwargs["timeout"] == BASH_DEFAULT_TIMEOUT_SECONDS
        assert last_await(run).kwargs["envs"] == {"GAIA_X": "1"}
        assert result == ScriptExited(
            exit_code=0,
            stdout="ok",
            stderr="",
            truncated=False,
            log_path=f"{runs_log_dir()}/run-1.log",
        )

    async def test_a_non_zero_exit_is_a_result(self) -> None:
        run = AsyncMock(
            side_effect=CommandExitException(stdout="part", stderr="boom", exit_code=2, error=None)
        )
        result, _ = await _run(run)
        assert (result.exit_code, result.stdout, result.stderr) == (2, "part", "boom")

    @pytest.mark.parametrize("error", [TimeoutException("deadline"), TimeoutError()])
    async def test_a_script_past_its_deadline_raises_for_the_sandbox_to_see(
        self, error: Exception
    ) -> None:
        with pytest.raises(ScriptTimeoutError) as timed_out:
            await _run(AsyncMock(side_effect=error))
        assert timed_out.value.timeout_seconds == BASH_DEFAULT_TIMEOUT_SECONDS

    async def test_long_output_comes_back_capped_and_the_log_keeps_all_of_it(self) -> None:
        stdout = "x" * 2 * (DEFAULT_HEAD_BYTES + DEFAULT_TAIL_BYTES)
        run = AsyncMock(return_value=SimpleNamespace(exit_code=0, stdout=stdout, stderr="e"))
        result, sbx = await _run(run)
        assert result.truncated is True
        assert "bytes truncated" in result.stdout
        assert len(result.stdout) < len(stdout)
        assert result.stderr == "e"
        log_path, body = sbx.files.write.await_args_list[-1].args
        assert log_path == result.log_path
        assert body == stdout + "\n---STDERR---\ne"

    async def test_a_failed_log_write_still_returns_the_scripts_output(self) -> None:
        log_path = f"{runs_log_dir()}/run-1.log"
        run = AsyncMock(return_value=SimpleNamespace(exit_code=0, stdout="ok", stderr=""))
        sbx = fake_sandbox(run)
        sbx.files.write.side_effect = OSError("disk full")
        result = await run_foreground(sbx, COMMAND, layout=WORKSPACE_LAYOUT)
        assert result == ScriptExited(
            exit_code=0, stdout="ok", stderr="", truncated=False, log_path=log_path
        )


@pytest.mark.unit
class TestScriptRefusal:
    @pytest.mark.parametrize(
        ("script", "reason"),
        [
            ("", "command cannot be empty"),
            ("   ", "command cannot be empty"),
            (
                "x" * (BASH_MAX_COMMAND_LENGTH + 1),
                f"command exceeds {BASH_MAX_COMMAND_LENGTH} characters",
            ),
            ("x" * BASH_MAX_COMMAND_LENGTH, None),
        ],
        ids=["empty", "blank", "long", "at_the_limit"],
    )
    def test_a_script_past_the_limits_is_refused_with_why(
        self, script: str, reason: str | None
    ) -> None:
        assert script_refusal(script) == reason


async def _run_script(
    run: AsyncMock, *, script: str = "python job.py"
) -> tuple[ScriptResult, AsyncMock, MagicMock]:
    sbx = fake_sandbox(run)
    acquire = acquire_yielding(sbx)
    with patch(f"{MODULE}.acquire_ephemeral_sandbox", new=acquire):
        result = await run_script(user_id=USER_ID, script=script, run_id="run-1", grant_id=GRANT_ID)
    return result, sbx, acquire


async def _refused(error: type[AppError], script: str = "python job.py") -> AppError:
    acquire = acquire_yielding(fake_sandbox(AsyncMock()))
    with patch(f"{MODULE}.acquire_ephemeral_sandbox", new=acquire), pytest.raises(error) as refused:
        await run_script(user_id=USER_ID, script=script, run_id="run-1", grant_id=GRANT_ID)
    acquire.assert_not_called()
    return refused.value


@pytest.mark.unit
@pytest.mark.usefixtures("code_mode_on")
class TestRunScript:
    async def test_the_scripts_token_carries_only_the_apps_grant(self) -> None:
        run = AsyncMock(return_value=SimpleNamespace(exit_code=0, stdout="ok", stderr=""))
        await _run_script(run)
        claims = verify_sandbox_token(
            last_await(run).kwargs["envs"]["GAIA_EXECUTE_TOKEN"], SandboxExecuteClaims
        )
        assert claims.effect is None
        assert claims.apps_read_only is False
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
        result, sbx, acquire = await _run_script(run)
        acquire.assert_called_once_with(
            USER_ID, lifetime_seconds=BASH_DEFAULT_TIMEOUT_SECONDS + EPHEMERAL_SANDBOX_GRACE_SECONDS
        )
        written = [call.args[0] for call in sbx.files.write.await_args_list]
        assert written[0] == f"{APP_RUN_LAYOUT.client_dir}/gaia.py"
        assert not any(path.startswith(WORKSPACE_ROOT) for path in written)
        assert last_await(run).args == ("python job.py",)
        assert last_await(run).kwargs["cwd"] == APP_RUN_LAYOUT.workdir
        assert last_await(run).kwargs["envs"]["PYTHONPATH"] == APP_RUN_LAYOUT.client_dir
        assert last_await(run).kwargs["timeout"] == BASH_DEFAULT_TIMEOUT_SECONDS
        assert result == ScriptExited(
            exit_code=0,
            stdout="ok",
            stderr="",
            truncated=False,
            log_path=f"{APP_RUN_LAYOUT.runs_dir}/run-1.log",
        )

    @pytest.mark.parametrize("error", [TimeoutException("deadline"), TimeoutError()])
    async def test_a_script_past_its_deadline_times_out_and_the_sandbox_sees_it(
        self, error: Exception
    ) -> None:
        result, _, acquire = await _run_script(AsyncMock(side_effect=error))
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
        refused = await _refused(InvalidScriptError, script)
        assert refused.status_code == 422
        assert refused.why == reason
        assert reason in refused.message
        assert str(BASH_MAX_COMMAND_LENGTH) in refused.fix

    async def test_a_script_that_runs_is_charged_to_the_users_run_code_quota(self) -> None:
        run = AsyncMock(return_value=SimpleNamespace(exit_code=0, stdout="ok", stderr=""))
        with patch(f"{MODULE}.enforce_tiered_limit", new=AsyncMock()) as charge:
            await _run_script(run)
        charge.assert_awaited_once_with(USER_ID, CONNECTED_APP_RUN_CODE_FEATURE_KEY)

    async def test_a_refused_script_is_not_charged(self) -> None:
        with (
            patch(f"{MODULE}.enforce_tiered_limit", new=AsyncMock()) as charge,
            pytest.raises(InvalidScriptError),
        ):
            await _run_script(AsyncMock(), script="   ")
        charge.assert_not_awaited()

    async def test_code_mode_off_for_the_scripts_user_runs_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        flag = AsyncMock(return_value=False)
        monkeypatch.setattr(f"{MODULE}.is_code_mode_enabled", flag)
        refused = await _refused(CodeModeDisabledError)
        assert refused.status_code == 403
        flag.assert_awaited_once_with(USER_ID)


@pytest.mark.unit
@pytest.mark.usefixtures("code_mode_on")
class TestArmCodeMode:
    @pytest.mark.parametrize("effect", list(AllowedEffect))
    async def test_the_client_is_seeded_and_the_token_carries_the_grant_and_sandbox(
        self, effect: AllowedEffect
    ) -> None:
        sbx = fake_sandbox()
        grant = ExecuteGrant(
            user_id=USER_ID,
            run_id="run-1",
            scoped_tool_names=None,
            effect=effect,
            app=None,
            apps_read_only=False,
        )

        envs = await arm_code_mode(sbx, grant, command_timeout_seconds=60, layout=WORKSPACE_LAYOUT)

        assert sbx.files.write.await_args_list[0].args[0] == f"{SANDBOX_CLIENT_DIR}/gaia.py"
        claims = verify_sandbox_token(envs["GAIA_EXECUTE_TOKEN"], SandboxExecuteClaims)
        assert claims.effect is effect
        assert (claims.user_id, claims.run_id) == (USER_ID, "run-1")
        assert claims.sandbox_id == FAKE_SANDBOX_ID


@pytest.mark.unit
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
        with pytest.raises(ScriptTimeoutError):
            await _run(AsyncMock(side_effect=TimeoutException("deadline")))
        assert _exit_code_count("timeout") == before + 1

    async def test_a_cancelled_script_is_counted_as_a_timeout_and_stays_cancelled(self) -> None:
        before = _exit_code_count("timeout")
        with pytest.raises(asyncio.CancelledError):
            await _run(AsyncMock(side_effect=asyncio.CancelledError()))
        assert _exit_code_count("timeout") == before + 1

    @pytest.mark.parametrize(
        "run",
        [
            AsyncMock(return_value=SimpleNamespace(exit_code=3, stdout="", stderr="")),
            AsyncMock(side_effect=RuntimeError("sandbox gone")),
        ],
        ids=["exited", "sandbox_fault"],
    )
    async def test_a_script_that_did_not_time_out_is_recorded_as_not_timed_out(
        self, run: AsyncMock
    ) -> None:
        with patch(f"{MODULE}._record_exit_code") as record, contextlib.suppress(RuntimeError):
            await _run(run)
        record.assert_called_once()
        assert record.call_args.kwargs["timed_out"] is False

    async def test_a_sandbox_fault_is_counted_as_catch_all_and_raised(self) -> None:
        before_catch_all = _exit_code_count("255")
        before_timeout = _exit_code_count("timeout")
        with pytest.raises(RuntimeError, match="sandbox gone"):
            await _run(AsyncMock(side_effect=RuntimeError("sandbox gone")))
        assert _exit_code_count("255") == before_catch_all + 1
        assert _exit_code_count("timeout") == before_timeout


@pytest.mark.unit
class TestCodeModeOff:
    @pytest.mark.parametrize(
        "unset", ["SANDBOX_EXECUTE_TOKEN_SECRET", "SANDBOX_EXECUTE_CALLBACK_URL"]
    )
    async def test_an_unconfigured_api_refuses_and_names_both_settings(
        self, monkeypatch: pytest.MonkeyPatch, unset: str
    ) -> None:
        monkeypatch.setattr(settings, "SANDBOX_EXECUTE_TOKEN_SECRET", "s" * 48)
        monkeypatch.setattr(settings, "SANDBOX_EXECUTE_CALLBACK_URL", "https://api.test/x")
        monkeypatch.setattr(settings, unset, None)
        refused = await code_mode_refusal(USER_ID)
        assert isinstance(refused, CodeModeDisabledError)
        assert refused.status_code == 503
        assert refused.message.startswith("Code mode is off")
        assert refused.message.endswith("Nothing ran.")
        assert (
            refused.why == "SANDBOX_EXECUTE_TOKEN_SECRET or SANDBOX_EXECUTE_CALLBACK_URL is unset"
        )
        assert (
            refused.fix
            == "Set SANDBOX_EXECUTE_TOKEN_SECRET and SANDBOX_EXECUTE_CALLBACK_URL on the API"
        )

    async def test_a_user_without_the_flag_is_refused(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "SANDBOX_EXECUTE_TOKEN_SECRET", "s" * 48)
        monkeypatch.setattr(settings, "SANDBOX_EXECUTE_CALLBACK_URL", "https://api.test/x")
        flag = AsyncMock(return_value=False)
        monkeypatch.setattr(f"{MODULE}.is_code_mode_enabled", flag)
        refused = await code_mode_refusal(USER_ID)
        flag.assert_awaited_once_with(USER_ID)
        assert isinstance(refused, CodeModeDisabledError)
        assert refused.status_code == 403
        assert refused.message.startswith("Code mode is off")
        assert refused.message.endswith("Nothing ran.")
        assert refused.why == "the CODE_MODE feature flag is off for this user"
        assert refused.fix == "Turn on the CODE_MODE feature flag for this user"

    @pytest.mark.usefixtures("code_mode_on")
    async def test_code_mode_on_refuses_nothing(self) -> None:
        assert await code_mode_refusal(USER_ID) is None
