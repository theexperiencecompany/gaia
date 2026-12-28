"""grep tool + shared _filter subprocess execution: behavior + hardening.

Exercises the real subprocess path (python as a generic vehicle, grep for
grep-specifics) and mocks only the JuiceFS boundary (open_user_file). The
hardening tests encode real risks: env exfil, output-cap runaway, child rlimits,
the stderr-pipe deadlock, and flag injection.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import shutil
import sys
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.runnables import RunnableConfig
import pytest
from tests.helpers import last_call

from app.agents.tools.coding import _filter
from app.agents.tools.coding._filter import FilterSpec, _cap, _resolve_binary, _run, run_file_filter
from app.agents.tools.coding.grep_tool import grep
from app.constants.offload import FILTER_MAX_MEMORY_BYTES, MAX_FILTER_OUTPUT_CHARS
from app.services.storage import JuiceFSUnavailable

PY = sys.executable
GREP = shutil.which("grep") or "grep"
CONFIG: RunnableConfig = {"configurable": {"user_id": "u1", "conversation_id": "c1"}}


def _mock_resolve(path: Path):
    return patch.object(_filter, "open_user_file", lambda _user_id, _rel: path.open("rb"))


async def _run_on(path: Path, program: str, args: list[str], *spec: Any) -> str:
    with path.open("rb") as file:
        return await _run(program, args, file, *spec)


async def _py(code: str, tmp_path: Path, ok=(0,), empty="(none)") -> str:
    # Run a python program via the real _run path; the program ignores the file.
    return await _run_on(_log(tmp_path), PY, ["-c", code], ok, empty, "py")


# --- _run behavior + exit codes ---------------------------------------------- #


async def test_run_returns_stdout(tmp_path: Path) -> None:
    assert await _py("import sys;sys.stdout.write('hello')", tmp_path) == "hello"


async def test_run_nonzero_exit_is_error(tmp_path: Path) -> None:
    out = await _py("import sys;sys.stderr.write('boom');sys.exit(2)", tmp_path)
    assert out.startswith("py error:")


async def test_run_empty_output_uses_empty_message(tmp_path: Path) -> None:
    assert await _py("pass", tmp_path) == "(none)"


# --- grep behavior ----------------------------------------------------------- #


def _log(tmp_path: Path) -> Path:
    f = tmp_path / "run.log"
    f.write_text("INFO ok\nERROR boom\ninfo again\n")
    return f


async def test_run_grep_match_has_line_numbers(tmp_path: Path) -> None:
    out = await _run_on(
        _log(tmp_path), GREP, ["-n", "-e", "ERROR", "--"], (0, 1), "(no matches)", "grep"
    )
    assert out.strip() == "2:ERROR boom"


async def test_run_grep_no_match_is_not_error(tmp_path: Path) -> None:
    out = await _run_on(
        _log(tmp_path), GREP, ["-n", "-e", "zzz", "--"], (0, 1), "(no matches)", "grep"
    )
    assert out == "(no matches)"


async def test_run_grep_invalid_regex_is_error(tmp_path: Path) -> None:
    out = await _run_on(
        _log(tmp_path), GREP, ["-n", "-e", "[", "--"], (0, 1), "(no matches)", "grep"
    )
    assert out.startswith("grep error:")


async def test_run_grep_binary_output_does_not_crash(tmp_path: Path) -> None:
    f = tmp_path / "bin.dat"
    f.write_bytes(b"needle\x00\xff\xfe\x80 here\n")
    out = await _run_on(f, GREP, ["-a", "-n", "-e", "needle", "--"], (0, 1), "(no matches)", "grep")
    assert "needle" in out  # invalid UTF-8 replaced, no UnicodeDecodeError


# --- security / hardening ---------------------------------------------------- #


async def test_security_no_shell_metachars(tmp_path: Path) -> None:
    pwn = tmp_path / "pwned"
    # The ";touch" is argv data to python (ignored), never a shell command.
    await _run_on(_log(tmp_path), PY, ["-c", "pass", f";touch {pwn}"], (0,), "(none)", "py")
    assert not pwn.exists()


async def test_security_env_is_not_inherited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GAIA_FAKE_SECRET", "leakme")
    out = await _py(
        "import os,sys;sys.stdout.write(os.environ.get('GAIA_FAKE_SECRET','ABSENT'))", tmp_path
    )
    assert "leakme" not in out
    assert out == "ABSENT"


async def test_security_output_cap_truncates(tmp_path: Path) -> None:
    out = await _py("import sys;sys.stdout.write('Z'*5_000_000)", tmp_path)
    assert "truncated" in out
    assert len(out) <= MAX_FILTER_OUTPUT_CHARS + 200


@pytest.mark.regression
async def test_output_cap_kill_does_not_hang_on_a_paused_stdout_pipe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: reaping the child from inside the drain hung on a paused, full stdout pipe; byte-at-a-time reads make it deterministic."""
    monkeypatch.setattr(_filter, "FILTER_TIMEOUT_SECONDS", 3)
    monkeypatch.setattr(_filter, "_READ_CHUNK", 1)
    monkeypatch.setattr(_filter, "_MAX_OUTPUT_BYTES", 4)

    out = await _py("import sys;sys.stdout.write('Z'*5_000_000)", tmp_path)

    assert "truncated" in out


@pytest.mark.regression
async def test_timeout_reaps_a_child_whose_stdout_is_still_buffered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: the timeout path hangs the same way on a paused stdout pipe, with no upper bound."""
    monkeypatch.setattr(_filter, "FILTER_TIMEOUT_SECONDS", 1)
    monkeypatch.setattr(_filter, "_READ_CHUNK", 1)  # fall behind the child
    monkeypatch.setattr(_filter, "_MAX_OUTPUT_BYTES", 100_000_000)  # never cap

    out = await asyncio.wait_for(
        _py("import sys;sys.stdout.write('Z'*5_000_000)", tmp_path), timeout=20
    )

    assert "timed out" in out


async def test_security_child_resource_limits_are_applied(tmp_path: Path) -> None:
    code = (
        "import resource;"
        "print(resource.getrlimit(resource.RLIMIT_AS)[0],"
        "resource.getrlimit(resource.RLIMIT_FSIZE)[0])"
    )
    out = await _py(code, tmp_path)
    soft_as, soft_fsize = out.split()
    assert int(soft_fsize) == 0  # read-only: no file writes (all platforms)
    if sys.platform == "linux":
        assert int(soft_as) == FILTER_MAX_MEMORY_BYTES  # prod memory ceiling


async def test_child_fsize_zero_does_not_block_stdout_pipe(tmp_path: Path) -> None:
    out = await _py("import sys;sys.stdout.write('Z'*20000)", tmp_path)
    assert out.count("Z") == 20000  # FSIZE=0 forbids file writes, not the pipe


async def test_large_stderr_small_stdout_does_not_deadlock(tmp_path: Path) -> None:
    # >64KB stderr (Linux pipe buffer) with empty stdout must not deadlock the
    # stdout drain into a spurious timeout. Outer 10s bound is the assertion.
    code = "import sys;sys.stderr.write('x'*300000)"
    out = await asyncio.wait_for(_py(code, tmp_path), timeout=10)
    assert "timed out" not in out


async def test_multibyte_output_truncation_no_crash(tmp_path: Path) -> None:
    out = await _py("import sys;sys.stdout.write('€'*60000)", tmp_path)  # € = 3 bytes
    assert "truncated" in out
    out.encode("utf-8")  # decoded result is valid text, no surrogate/exception


# --- _cap / _resolve_binary -------------------------------------------------- #


def test_cap_passthrough_under_limit() -> None:
    assert _cap("short", truncated=False) == "short"


def test_cap_truncates_over_limit() -> None:
    out = _cap("x" * (MAX_FILTER_OUTPUT_CHARS + 50), truncated=False)
    assert "truncated" in out and len(out) <= MAX_FILTER_OUTPUT_CHARS + 200


def test_cap_truncated_flag_forces_marker() -> None:
    assert "truncated" in _cap("tiny", truncated=True)


def test_resolve_binary_unknown_raises() -> None:
    with pytest.raises(FileNotFoundError):
        _resolve_binary("definitely-not-a-real-binary-xyz")


def test_resolve_binary_known_is_absolute() -> None:
    assert _resolve_binary("grep").startswith("/")


# --- run_file_filter orchestration + error branches -------------------------- #


async def test_run_file_filter_bad_path_is_error() -> None:
    out = await run_file_filter(
        config=CONFIG,
        args=["-n", "-e", "x", "--"],
        path="",
        spec=FilterSpec(
            binary="grep", ok_returncodes=(0, 1), empty_message="(no matches)", error_label="grep"
        ),
    )
    assert out.startswith("Error:")


async def test_run_file_filter_workspace_root_rejected_clearly() -> None:
    out = await run_file_filter(
        config=CONFIG,
        args=["-n", "-e", "x", "--"],
        path="/workspace",
        spec=FilterSpec(
            binary="grep", ok_returncodes=(0, 1), empty_message="(no matches)", error_label="grep"
        ),
    )
    assert out.startswith("Error:") and out.strip() != "Error:"


async def test_run_file_filter_file_not_found_is_error() -> None:
    with patch.object(
        _filter, "open_user_file", MagicMock(side_effect=FileNotFoundError("g/x.jsonl"))
    ):
        out = await run_file_filter(
            config=CONFIG,
            args=["-n", "-e", "x", "--"],
            path="g/x.jsonl",
            spec=FilterSpec(
                binary="grep",
                ok_returncodes=(0, 1),
                empty_message="(no matches)",
                error_label="grep",
            ),
        )
    assert out == "Error: g/x.jsonl"


async def test_run_file_filter_surfaces_juicefs_unavailable() -> None:
    with patch.object(
        _filter, "open_user_file", MagicMock(side_effect=JuiceFSUnavailable("no mount"))
    ):
        out = await run_file_filter(
            config=CONFIG,
            args=["-n", "-e", "x", "--"],
            path="x.jsonl",
            spec=FilterSpec(
                binary="grep",
                ok_returncodes=(0, 1),
                empty_message="(no matches)",
                error_label="grep",
            ),
        )
    assert "Error running grep" in out and "no mount" in out


async def test_run_file_filter_happy_path(tmp_path: Path) -> None:
    with _mock_resolve(_log(tmp_path)):
        out = await run_file_filter(
            config=CONFIG,
            args=["-n", "-e", "ERROR", "--"],
            path="run.log",
            spec=FilterSpec(
                binary="grep",
                ok_returncodes=(0, 1),
                empty_message="(no matches)",
                error_label="grep",
            ),
        )
    assert out.strip() == "2:ERROR boom"


async def test_run_file_filter_asks_whether_the_run_may_open_the_path_it_resolved() -> None:
    gate = AsyncMock(side_effect=ValueError("closed"))
    with patch.object(_filter, "require_open_path", gate):
        out = await run_file_filter(
            config=CONFIG,
            args=[],
            path="/workspace/memory/../memory/user.md",
            spec=FilterSpec(
                binary="grep", ok_returncodes=(0,), empty_message="", error_label="grep"
            ),
        )
    assert out == "Error: closed"
    gate.assert_awaited_once_with(CONFIG, "/workspace/memory/user.md")


async def test_run_file_filter_resolves_relative_paths_against_the_session_dir() -> None:
    """A relative path must join the caller's session root, not /workspace, or every tool reads the wrong file."""
    mock_resolve = MagicMock(side_effect=FileNotFoundError("ignored"))
    with patch.object(_filter, "open_user_file", mock_resolve):
        await run_file_filter(
            config=CONFIG,
            args=["-n", "-e", "ERROR", "--"],
            path="run.log",
            spec=FilterSpec(
                binary="grep",
                ok_returncodes=(0, 1),
                empty_message="(no matches)",
                error_label="grep",
            ),
        )

    user_arg, rel_arg = last_call(mock_resolve).args
    assert user_arg == "u1"
    assert rel_arg == "sessions/c1/run.log"


# --- grep tool (ainvoke) ----------------------------------------------------- #


async def test_grep_tool_ignore_case(tmp_path: Path) -> None:
    f = tmp_path / "log.txt"
    f.write_text("WARNING here\ninfo there\n")
    with _mock_resolve(f):
        out = await grep.ainvoke(
            {"pattern": "warning", "path": "log.txt", "ignore_case": True}, config=CONFIG
        )
    assert "WARNING here" in out


async def test_grep_tool_pattern_dash_is_literal_not_flag(tmp_path: Path) -> None:
    f = tmp_path / "log.txt"
    f.write_text("value -i is here\nplain line\n")
    with _mock_resolve(f):
        out = await grep.ainvoke({"pattern": "-i", "path": "log.txt"}, config=CONFIG)
    assert "value -i is here" in out  # -e keeps a flag-looking pattern literal


@pytest.mark.regression
async def test_grep_tool_alternation_matches_any_branch(tmp_path: Path) -> None:
    # Regression: the tool ran basic regex, where `|` is a literal character, so
    # `job|recruit|hiring` matched nothing in a mailbox full of job alerts.
    f = tmp_path / "mail.jsonl"
    f.write_text(
        '{"subject": "New job: Full Stack Engineer"}\n'
        '{"subject": "Weekly error digest"}\n'
        '{"subject": "We are Hiring founders"}\n'
    )
    with _mock_resolve(f):
        out = await grep.ainvoke(
            {"pattern": "job|recruit|hiring", "path": "mail.jsonl", "ignore_case": True},
            config=CONFIG,
        )
    assert out.splitlines() == [
        '1:{"subject": "New job: Full Stack Engineer"}',
        '3:{"subject": "We are Hiring founders"}',
    ]


@pytest.mark.regression
async def test_grep_tool_alternation_also_works_case_sensitively(tmp_path: Path) -> None:
    f = tmp_path / "mail.jsonl"
    f.write_text('{"subject": "New job"}\n{"subject": "digest"}\n{"subject": "recruit now"}\n')
    with _mock_resolve(f):
        out = await grep.ainvoke({"pattern": "job|recruit", "path": "mail.jsonl"}, config=CONFIG)
    assert out.splitlines() == ['1:{"subject": "New job"}', '3:{"subject": "recruit now"}']


async def test_grep_tool_reports_no_matches_for_a_miss(tmp_path: Path) -> None:
    """Grep exits 1 on a miss, which must read as an answer and not as an error."""
    with _mock_resolve(_log(tmp_path)):
        out = await grep.ainvoke({"pattern": "zzz", "path": "run.log"}, config=CONFIG)

    assert out == "(no matches)"


async def test_a_failed_filter_run_is_logged_under_its_tool(tmp_path: Path) -> None:
    with (
        _mock_resolve(_log(tmp_path)),
        patch.object(_filter, "_run", AsyncMock(side_effect=RuntimeError("boom"))),
        patch.object(_filter, "log") as log,
    ):
        await grep.ainvoke({"pattern": "x", "path": "run.log"}, config=CONFIG)

    assert log.error.call_args.kwargs["tool_name"] == "grep"


async def test_run_file_filter_hands_the_spec_to_the_run(tmp_path: Path) -> None:
    spec = FilterSpec(binary=PY, ok_returncodes=(0,), empty_message="nothing", error_label="py")

    with _mock_resolve(_log(tmp_path)):
        empty = await run_file_filter(config=CONFIG, args=["-c", "pass"], path="f", spec=spec)
        failed = await run_file_filter(
            config=CONFIG, args=["-c", "raise SystemExit(2)"], path="f", spec=spec
        )

    assert empty == "nothing"
    assert failed == "py exited with code 2"
