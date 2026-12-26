"""Layer 3 — bash _run_foreground: non-zero exits are RESULTS, not tool errors.

The bug: commands.run raises CommandExitException on any non-zero exit, and the
old code let it propagate → every failing command (grep no-match, failing test)
was reported as "Error executing command" with the exit code/output lost. These
assert the exit code + stdout + stderr are surfaced normally.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch

from e2b import CommandExitException, TimeoutException
import pytest

from app.agents.tools.coding import bash_tool
from app.agents.tools.coding.bash_tool import _BashInvocation, _run_foreground
from app.services.sandbox import script_run
from app.services.sandbox.script_run import ScriptTimeoutError, _record_exit_code
from shared.py.wide_events import log


def _invocation(command: str, timeout: int = 60) -> _BashInvocation:
    return _BashInvocation(
        user_id="u1",
        run_id="rid",
        command=command,
        cwd="/workspace",
        timeout=timeout,
        background=False,
        session_id=None,
        config={},
        scoped_tools=None,
    )


def _sbx_with_run(run_mock: AsyncMock) -> AsyncMock:
    sbx = AsyncMock()
    sbx.commands = SimpleNamespace(run=run_mock)
    sbx.files = AsyncMock()  # _persist_run_log calls files.write
    return sbx


async def test_zero_exit_returns_exit_code_and_streams() -> None:
    run = AsyncMock(return_value=SimpleNamespace(exit_code=0, stdout="done", stderr=""))
    result = await _run_foreground(_sbx_with_run(run), _invocation("echo done"))
    assert "exit_code: 0" in result.text
    assert "done" in result.text
    assert (result.exit_code, result.failed) == (0, False)


async def test_nonzero_exit_is_surfaced_as_result_not_error() -> None:
    # grep-style: exit 1, real stdout/stderr. Must be a normal result.
    run = AsyncMock(
        side_effect=CommandExitException(
            stdout="partial out", stderr="grep: no match", exit_code=1, error=None
        )
    )
    result = await _run_foreground(_sbx_with_run(run), _invocation("grep x f"))
    out = result.text
    assert (result.exit_code, result.failed) == (1, True)
    assert "exit_code: 1" in out, "a non-zero exit must report its code, not raise"
    assert "partial out" in out
    assert "grep: no match" in out
    assert "Error executing command" not in out


async def test_the_model_sees_the_exit_code_then_labelled_stdout_and_stderr() -> None:
    run = AsyncMock(
        side_effect=CommandExitException(
            stdout="partial out", stderr="grep: no match", exit_code=1, error=None
        )
    )
    with patch("app.agents.tools.coding.bash_tool.safe_emit") as emit:
        result = await _run_foreground(_sbx_with_run(run), _invocation("grep x f"))
    assert result.text == "exit_code: 1\n\nstdout:\npartial out\n\nstderr:\ngrep: no match"
    assert emit.call_args_list[-1] == call(
        {"bash_data": {"id": "rid", "status": "exited", "exit_code": 1}}, session_id=None
    )


@pytest.mark.parametrize("code", [1, 2, 127, 137, 255])
async def test_various_nonzero_exit_codes_surface(code: int) -> None:
    run = AsyncMock(
        side_effect=CommandExitException(stdout="", stderr="boom", exit_code=code, error=None)
    )
    result = await _run_foreground(_sbx_with_run(run), _invocation("cmd"))
    assert f"exit_code: {code}" in result.text
    assert (result.exit_code, result.failed) == (code, True)


async def test_command_timeout_propagates_as_a_command_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A command deadline must propagate (acquire_sandbox decides eviction), not be
    # swallowed as a normal result, and must carry the deadline the command missed.
    recorded: list[tuple[int | None, bool]] = []
    monkeypatch.setattr(
        script_run,
        "_record_exit_code",
        lambda code, *, timed_out: recorded.append((code, timed_out)),
    )
    run = AsyncMock(side_effect=TimeoutException("exceeding 'timeout'"))
    with pytest.raises(ScriptTimeoutError) as timed_out:
        await _run_foreground(_sbx_with_run(run), _invocation("sleep 999", 7))
    assert "within 7s" in str(timed_out.value)
    # The dashboard's timeout bucket must see it, or a slow command looks clean.
    assert recorded == [(None, True)]


def test_metrics_failure_does_not_break_exit_code_recording(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The Prometheus counter is a side channel — if incrementing it blows up
    # (e.g. a bad label value, registry corruption), that must never surface
    # as a failure of the command that just finished executing.
    broken_counter = MagicMock()
    broken_counter.labels.side_effect = ValueError("boom: bad label")
    monkeypatch.setattr(script_run, "_BASH_EXIT_CODE_TOTAL", broken_counter)
    warning_mock = MagicMock()
    monkeypatch.setattr(log, "warning", warning_mock)

    _record_exit_code(0, timed_out=False)  # must not raise

    warning_mock.assert_called_once()
    assert warning_mock.call_args.kwargs["error_type"] == "ValueError"


async def test_a_command_refused_before_it_runs_is_a_failed_run() -> None:
    request = bash_tool._BashRequest(
        command="  ", cwd="", timeout=5, background=False, run_todo_id=None
    )

    result = await bash_tool._run_bash(
        config={"configurable": {}}, request=request, scoped_tools=None
    )

    assert result == bash_tool._BashResult("Error: command cannot be empty", failed=True)


def test_an_error_emitted_for_a_run_is_returned_as_its_failed_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    emit = MagicMock()
    monkeypatch.setattr(bash_tool, "safe_emit", emit)

    result = bash_tool._emit_bash_error("r1", "boom", "Error: boom", "s1")

    assert result == bash_tool._BashResult("Error: boom", failed=True)
    emit.assert_called_once()


async def test_truncated_output_appends_full_log_pointer() -> None:
    huge = "x" * 20_000
    run = AsyncMock(return_value=SimpleNamespace(exit_code=0, stdout=huge, stderr=""))
    result = await _run_foreground(_sbx_with_run(run), _invocation("cat big.log"))
    assert "[output truncated; full log at " in result.text
    assert "rid.log]" in result.text
