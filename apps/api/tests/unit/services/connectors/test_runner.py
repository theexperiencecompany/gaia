"""The runner's shared pieces: output capping, a login's output queue and ~/ path resolution."""

import pytest

from app.constants.sandbox import SANDBOX_USER_HOME
from app.services.connectors import runner
from app.services.connectors.runner import (
    CappedOutput,
    LoginOutput,
    RunnerNotReadyError,
    RunOutcome,
    RunResult,
    capped,
    run_result,
    runner_path,
)


def test_output_under_the_cap_is_kept_whole() -> None:
    out = CappedOutput(max_bytes=10)
    out.add("hello")
    out.add("world")

    assert (out.text, out.capped) == ("helloworld", False)


def test_output_past_the_cap_is_cut_at_the_cap_and_later_output_dropped() -> None:
    out = CappedOutput(max_bytes=8)
    out.add("12345")
    out.add("67890")
    out.add("more")

    assert (out.text, out.capped) == ("12345678", True)


def test_a_cut_mid_character_drops_the_partial_character() -> None:
    out = CappedOutput(max_bytes=4)
    out.add("ab€")

    assert (out.text, out.capped) == ("ab", True)
    assert len(out.text.encode()) <= 4


def test_a_home_path_resolves_under_the_runner_home() -> None:
    assert runner_path("~/.config/gh/hosts.yml") == f"{SANDBOX_USER_HOME}/.config/gh/hosts.yml"
    assert runner_path("/etc/x") == "/etc/x"


def test_a_relative_path_is_refused() -> None:
    with pytest.raises(ValueError, match="absolute or starts with ~/"):
        runner_path("config/x")


def test_a_result_carries_the_milliseconds_since_the_run_started(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.services.connectors.runner.time.monotonic", lambda: 12.0)

    result = run_result(RunOutcome.OK, 0, capped("out"), CappedOutput(), started=10.5)

    assert result == RunResult(RunOutcome.OK, 0, "out", "", output_capped=False, duration_ms=1500)


def test_a_runner_that_never_reached_the_command_says_why_in_its_error() -> None:
    result = RunResult(RunOutcome.INSTALL_FAILED, None, "", "sha256 mismatch")

    error = RunnerNotReadyError(result)

    assert (str(error), error.result) == ("sha256 mismatch", result)


async def test_a_login_read_joins_what_arrived_then_reads_none_once_it_exited() -> None:
    output = LoginOutput()
    output.add("Open ")
    output.add("")
    output.add("https://github.com/login/device")
    output.close()

    assert await output.read(timeout=1) == "Open https://github.com/login/device"
    assert await output.read(timeout=5) is None


async def test_a_running_login_read_joins_every_piece_queued_so_far() -> None:
    output = LoginOutput()
    output.add("Enter code ")
    output.add("ABCD-1234")

    assert await output.read(timeout=1) == "Enter code ABCD-1234"
    assert await output.read(timeout=0.01) == ""


async def test_a_login_that_exited_with_nothing_more_to_say_reads_none() -> None:
    output = LoginOutput()
    output.close()

    assert await output.read(timeout=1) is None
    assert await output.read(timeout=5) is None


async def test_a_quiet_live_login_reads_as_empty_after_the_timeout() -> None:
    assert await LoginOutput().read(timeout=0.01) == ""


async def test_a_flood_the_driver_has_not_read_is_dropped_and_reading_makes_room(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(runner, "LOGIN_UNREAD_MAX_CHARS", 4)
    output = LoginOutput()
    for piece in ("ab", "", "cd", "ef"):
        output.add(piece)

    assert await output.read(timeout=0.01) == "abcd"
    output.add("gh")
    output.add("ij")
    output.add("kl")
    assert await output.read(timeout=0.01) == "ghij"


async def test_output_one_char_under_the_limit_still_takes_the_next_piece(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(runner, "LOGIN_UNREAD_MAX_CHARS", 3)
    output = LoginOutput()
    for piece in ("ab", "cd", "ef"):
        output.add(piece)

    assert await output.read(timeout=0.01) == "abcd"
