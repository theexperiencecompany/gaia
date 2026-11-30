"""A drafted connector is saved only if its verify call refuses a made-up key as an auth failure."""

from unittest.mock import AsyncMock, patch

import pytest

from app.models.connector_models import ConnectorSpec
from app.services.connectors.runner import RunOutcome
from app.services.connectors.selection import ConnectorRunnerUnavailableError
from app.services.connectors.self_check import BAD_KEY, verify_problem
from app.services.connectors.service import CallFailure, ConnectorCallResult
from tests.connector_factories import make_connector_spec

MODULE = "app.services.connectors.self_check"
RESEND = make_connector_spec("rest")


def _result(
    failure: CallFailure | None,
    stderr: str = "",
    stdout: str = "",
    outcome: RunOutcome | None = None,
) -> ConnectorCallResult:
    return ConnectorCallResult(
        outcome=outcome or (RunOutcome.OK if failure is None else RunOutcome.EXIT_NONZERO),
        is_write=False,
        exit_code=0 if failure is None else 1,
        stdout=stdout,
        stderr=stderr,
        failure=failure,
        output_capped=False,
        duration_ms=1,
        command="GET /domains",
    )


async def _check(
    spec: ConnectorSpec, ran: ConnectorCallResult | Exception
) -> tuple[str | None, AsyncMock]:
    run = AsyncMock(side_effect=[ran])
    with patch(f"{MODULE}.run_with_credential", run), patch(f"{MODULE}.log"):
        return await verify_problem(spec), run


async def test_a_verify_call_that_refuses_the_made_up_key_passes_and_ran_with_it() -> None:
    problem, run = await _check(RESEND, _result(CallFailure.AUTH, stderr="HTTP 401"))

    assert problem is None
    assert run.await_args is not None
    assert run.await_args.args[2].values == {"api_key": BAD_KEY}


async def test_a_verify_call_an_unauthenticated_endpoint_answers_is_named_for_the_agent() -> None:
    problem, _ = await _check(RESEND, _result(None, stdout="HTTP 200 ok"))

    assert problem is not None
    assert "succeeded with a made-up key" in problem


async def test_a_verify_call_that_fails_for_another_reason_names_what_it_printed() -> None:
    problem, _ = await _check(RESEND, _result(CallFailure.EXIT, stderr="HTTP 400 missing body"))

    assert problem is not None
    assert "not as an auth refusal: HTTP 400 missing body" in problem


async def test_a_failed_install_is_the_agents_to_fix() -> None:
    problem, _ = await _check(
        RESEND,
        _result(CallFailure.INSTALL, stderr="sha256 mismatch", outcome=RunOutcome.INSTALL_FAILED),
    )

    assert problem is not None
    assert "install failed: sha256 mismatch" in problem


@pytest.mark.parametrize("failure", [CallFailure.TIMEOUT, CallFailure.RUNNER])
async def test_a_check_the_runner_could_not_finish_blocks_nothing(failure: CallFailure) -> None:
    problem, _ = await _check(RESEND, _result(failure, outcome=RunOutcome.TIMEOUT))

    assert problem is None


async def test_no_sandbox_skips_the_check() -> None:
    problem, _ = await _check(RESEND, ConnectorRunnerUnavailableError())

    assert problem is None


async def test_a_login_only_connector_has_no_key_to_make_up() -> None:
    cli = make_connector_spec("cli_login")
    login_only = cli.model_copy(update={"auth": [cli.cli_login]})

    problem, run = await _check(login_only, _result(None))

    assert problem is None
    run.assert_not_awaited()


async def test_a_verify_call_that_is_not_a_call_is_named_before_any_run() -> None:
    bad = RESEND.model_copy(update={"verify": RESEND.verify.model_copy(update={"args": ["GET"]})})

    problem, run = await _check(bad, _result(CallFailure.AUTH))

    assert problem is not None
    assert "not a valid call" in problem
    run.assert_not_awaited()
