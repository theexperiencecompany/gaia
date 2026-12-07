"""script_run: one foreground script in the user's sandbox, with code mode's client armed."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from e2b import CommandExitException, TimeoutException
import pytest

from app.agents.workspace.paths import WORKSPACE_ROOT, runs_log_dir
from app.config.settings import settings
from app.constants.execute import SANDBOX_CLIENT_DIR
from app.constants.sandbox import BASH_DEFAULT_TIMEOUT_SECONDS, BASH_MAX_COMMAND_LENGTH
from app.models.execute_models import AllowedEffect, ConnectedApp
from app.services.sandbox.execute_token import verify_execute_token
from app.services.sandbox.script_run import (
    CodeModeDisabledError,
    InvalidScriptError,
    ScriptExited,
    ScriptTimedOut,
    run_script,
)
from app.utils.output_limiter import DEFAULT_HEAD_BYTES, DEFAULT_TAIL_BYTES

MODULE = "app.services.sandbox.script_run"
USER_ID = "u1"
APP = ConnectedApp(grant_id="grant-claude", name="Claude")


def _sbx(run: AsyncMock) -> SimpleNamespace:
    return SimpleNamespace(sandbox_id="sbx-9", commands=SimpleNamespace(run=run), files=AsyncMock())


def _acquire(sbx: object) -> MagicMock:
    manager = MagicMock()
    manager.__aenter__ = AsyncMock(return_value=sbx)
    manager.__aexit__ = AsyncMock(return_value=False)
    return MagicMock(return_value=manager)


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
) -> tuple[object, SimpleNamespace, MagicMock]:
    sbx = _sbx(run)
    acquire = _acquire(sbx)
    with patch(f"{MODULE}.acquire_sandbox", new=acquire):
        result = await run_script(
            user_id=USER_ID, script=script, effect=effect, run_id="run-1", app=APP
        )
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
        claims = verify_execute_token(run.await_args.kwargs["envs"]["GAIA_EXECUTE_TOKEN"])
        assert claims.effect is effect
        assert claims.app == APP
        assert claims.user_id == USER_ID
        assert claims.run_id == "run-1"
        assert claims.stream_id is None
        assert claims.sandbox_id == "sbx-9"
        assert claims.scoped_tool_names is None

    async def test_the_client_is_seeded_and_the_script_runs_at_the_workspace_root(self) -> None:
        run = AsyncMock(return_value=SimpleNamespace(exit_code=0, stdout="ok", stderr=""))
        result, sbx, _ = await _run(run)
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
        "script", ["", "   ", "x" * (BASH_MAX_COMMAND_LENGTH + 1)], ids=["empty", "blank", "long"]
    )
    async def test_a_script_past_the_limits_runs_nothing(self, script: str) -> None:
        acquire = _acquire(_sbx(AsyncMock()))
        with patch(f"{MODULE}.acquire_sandbox", new=acquire), pytest.raises(InvalidScriptError):
            await run_script(
                user_id=USER_ID,
                script=script,
                effect=AllowedEffect.READ_WRITE,
                run_id="run-1",
                app=APP,
            )
        acquire.assert_not_called()


@pytest.mark.unit
class TestCodeModeOff:
    async def _refused(self) -> CodeModeDisabledError:
        acquire = _acquire(_sbx(AsyncMock()))
        with (
            patch(f"{MODULE}.acquire_sandbox", new=acquire),
            pytest.raises(CodeModeDisabledError) as refused,
        ):
            await run_script(
                user_id=USER_ID,
                script="python job.py",
                effect=AllowedEffect.READ_WRITE,
                run_id="run-1",
                app=APP,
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
        assert "CODE_MODE" in refused.fix
