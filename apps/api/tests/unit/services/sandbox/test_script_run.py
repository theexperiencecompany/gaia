"""script_run: one foreground script in the user's sandbox, with code mode's client armed."""

from __future__ import annotations

import asyncio
import contextlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from e2b import CommandExitException, TimeoutException
from prometheus_client import REGISTRY
import pytest

from app.agents.workspace.paths import WORKSPACE_ROOT, runs_log_dir
from app.config.settings import settings
from app.constants.execute import SANDBOX_CLIENT_DIR
from app.constants.sandbox import BASH_DEFAULT_TIMEOUT_SECONDS, BASH_MAX_COMMAND_LENGTH
from app.models.execute_models import AllowedEffect
from app.services.sandbox.execute_token import SandboxExecuteClaims, verify_sandbox_token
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
    run: AsyncMock,
    *,
    script: str = "python job.py",
    effect: AllowedEffect = AllowedEffect.READ_WRITE,
) -> tuple[object, AsyncMock, MagicMock]:
    sbx = fake_sandbox(run)
    acquire = acquire_yielding(sbx)
    with patch(f"{MODULE}.acquire_sandbox", new=acquire):
        result = await run_script(user_id=USER_ID, script=script, effect=effect, run_id="run-1")
    return result, sbx, acquire


@pytest.mark.unit
@pytest.mark.usefixtures("code_mode_on")
class TestRunScript:
    @pytest.mark.parametrize("effect", list(AllowedEffect))
    async def test_the_scripts_token_carries_the_effect_it_was_given(
        self, effect: AllowedEffect
    ) -> None:
        run = AsyncMock(return_value=SimpleNamespace(exit_code=0, stdout="ok", stderr=""))
        await _run(run, effect=effect)
        claims = verify_sandbox_token(
            run.await_args.kwargs["envs"]["GAIA_EXECUTE_TOKEN"], SandboxExecuteClaims
        )
        assert claims.effect is effect
        assert claims.user_id == USER_ID
        assert claims.run_id == "run-1"
        assert claims.stream_id is None
        assert claims.sandbox_id == FAKE_SANDBOX_ID
        assert claims.scoped_tool_names is None

    async def test_the_client_is_seeded_and_the_script_runs_at_the_workspace_root(self) -> None:
        run = AsyncMock(return_value=SimpleNamespace(exit_code=0, stdout="ok", stderr=""))
        result, sbx, acquire = await _run(run)
        acquire.assert_called_once_with(USER_ID)
        assert sbx.files.write.await_args_list[0].args[0] == f"{SANDBOX_CLIENT_DIR}/gaia.py"
        assert run.await_args.args == ("python job.py",)
        assert run.await_args.kwargs["cwd"] == WORKSPACE_ROOT
        assert run.await_args.kwargs["timeout"] == BASH_DEFAULT_TIMEOUT_SECONDS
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
        result, _, _ = await _run(run)
        assert isinstance(result, ScriptExited)
        assert (result.exit_code, result.stdout, result.stderr) == (2, "part", "boom")

    @pytest.mark.parametrize("error", [TimeoutException("deadline"), TimeoutError()])
    async def test_a_script_past_its_deadline_times_out_and_the_sandbox_sees_it(
        self, error: Exception
    ) -> None:
        result, _, acquire = await _run(AsyncMock(side_effect=error))
        assert result == ScriptTimedOut(timeout_seconds=BASH_DEFAULT_TIMEOUT_SECONDS)
        # The failure crosses acquire_sandbox, so its liveness probe can evict a dead sandbox.
        assert acquire.return_value.__aexit__.await_args.args[0] is not None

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
            patch(f"{MODULE}.acquire_sandbox", new=acquire),
            pytest.raises(InvalidScriptError) as refused,
        ):
            await run_script(
                user_id=USER_ID,
                script=script,
                effect=AllowedEffect.READ_WRITE,
                run_id="run-1",
            )
        acquire.assert_not_called()
        assert refused.value.status_code == 422
        assert refused.value.why == reason
        assert reason in refused.value.message
        assert str(BASH_MAX_COMMAND_LENGTH) in refused.value.fix

    async def test_a_failed_log_write_still_returns_the_scripts_output(self) -> None:
        log_path = f"{runs_log_dir()}/run-1.log"

        async def write(path: str, _body: str) -> None:
            if path == log_path:
                raise OSError("disk full")

        run = AsyncMock(return_value=SimpleNamespace(exit_code=0, stdout="ok", stderr=""))
        sbx = fake_sandbox(run)
        sbx.files.write.side_effect = write
        with patch(f"{MODULE}.acquire_sandbox", new=acquire_yielding(sbx)):
            result = await run_script(
                user_id=USER_ID,
                script="python job.py",
                effect=AllowedEffect.READ_WRITE,
                run_id="run-1",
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
    async def _refused(self) -> CodeModeDisabledError:
        acquire = acquire_yielding(fake_sandbox(AsyncMock()))
        with (
            patch(f"{MODULE}.acquire_sandbox", new=acquire),
            pytest.raises(CodeModeDisabledError) as refused,
        ):
            await run_script(
                user_id=USER_ID,
                script="python job.py",
                effect=AllowedEffect.READ_WRITE,
                run_id="run-1",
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
        refused = await self._refused()
        flag.assert_awaited_once_with(USER_ID)
        assert refused.status_code == 403
        assert refused.message.startswith("Code mode is off")
        assert refused.message.endswith("Nothing ran.")
        assert refused.why == "the CODE_MODE feature flag is off for this user"
        assert refused.fix == "Turn on the CODE_MODE feature flag for this user"
