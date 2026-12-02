"""A drafted connector is saved only if its verify call refuses a made-up key as an auth failure."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.connector_auth import (
    CredentialField,
    FieldInput,
    InvalidConnectorKeyError,
)
from app.models.connector_credentials import (
    CliLoginCredential,
)
from app.models.connector_models import ConnectorSpec, IdentityExtractor
from app.services.connectors.runner import RunnerKind, RunOutcome
from app.services.connectors.selection import ConnectorRunnerUnavailableError
from app.services.connectors.self_check import (
    BAD_KEY,
    bad_credential,
    key_credential,
    probe_bad_key,
    verify_problem,
)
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
        runner=RunnerKind.E2B,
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
    assert run.await_args.args[:2] == (RESEND, RESEND.verify.args)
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


async def test_a_login_only_verify_that_refuses_a_signed_out_call_passes() -> None:
    cli = make_connector_spec("cli_login")
    login_only = cli.model_copy(update={"auth": [cli.cli_login]})

    problem, run = await _check(login_only, _result(CallFailure.AUTH, stderr="not logged in"))

    assert problem is None
    assert run.await_args is not None
    assert run.await_args.args[2] == CliLoginCredential(files={})


async def test_a_login_only_verify_that_succeeds_signed_out_is_rejected() -> None:
    cli = make_connector_spec("cli_login")
    login_only = cli.model_copy(update={"auth": [cli.cli_login]})

    problem, _ = await _check(login_only, _result(None, stdout='{"authenticated": false}'))

    assert problem is not None
    assert "succeeded with no sign-in" in problem


async def test_a_verify_call_that_is_not_a_call_is_named_before_any_run() -> None:
    bad = RESEND.model_copy(update={"verify": RESEND.verify.model_copy(update={"args": ["GET"]})})

    problem, run = await _check(bad, _result(CallFailure.AUTH))

    assert problem is not None
    assert "not a valid call" in problem
    run.assert_not_awaited()


def _identified_by(**identity: str) -> ConnectorSpec:
    verify = RESEND.verify.model_copy(update={"identity": IdentityExtractor(**identity)})
    return RESEND.model_copy(update={"verify": verify})


@pytest.mark.parametrize(
    "identity",
    [
        {"json_path": "data.remainingCredits"},
        {"json_path": "team.balance"},
        {"json_path": "usage.0.count"},
        {"regex": r"Credits left: (\d+)"},
        {"regex": r"Projects: ([0-9]+)"},
    ],
)
async def test_an_identity_that_names_a_number_is_sent_back_before_any_run(
    identity: dict[str, str],
) -> None:
    problem, run = await _check(_identified_by(**identity), _result(CallFailure.AUTH))

    assert problem is not None
    [read] = identity.values()
    assert f'"{read}" reads a number, not the account' in problem
    run.assert_not_awaited()


async def test_a_numeric_identity_is_sent_back_with_what_to_point_it_at() -> None:
    problem, _ = await _check(_identified_by(json_path="data.remainingCredits"), _result(None))

    assert problem == (
        'verify.identity json_path "data.remainingCredits" reads a number, not the account. '
        "Point it at an account label the verify output carries: an email, login, org or team "
        "name, or domain. If the output names no account, leave identity out."
    )


@pytest.mark.parametrize(
    "identity",
    [
        {"json_path": "data.0.email"},
        {"json_path": "team.name"},
        {"json_path": "usage.credits.email"},
        {"regex": r"as (\S+)"},
    ],
)
async def test_an_identity_that_names_the_account_passes(identity: dict[str, str]) -> None:
    problem, _ = await _check(_identified_by(**identity), _result(CallFailure.AUTH))

    assert problem is None


def _two_secret_spec(*extra: CredentialField) -> ConnectorSpec:
    key = RESEND.key
    assert key is not None
    fields = [
        CredentialField(name="access_id", label="Access ID"),
        CredentialField(name="secret", label="Secret"),
        *extra,
    ]
    auth = [key.model_copy(update={"fields": fields})]
    return RESEND.model_copy(update={"auth": auth})


def test_a_key_is_split_across_the_secret_fields_and_the_last_keeps_any_colons() -> None:
    credential = key_credential(_two_secret_spec(), "id-1:se:cret")

    assert credential.values == {"access_id": "id-1", "secret": "se:cret"}


@pytest.mark.parametrize("placeholder", ["e.g. us-east-1", "eg. us-east-1", "us-east-1"])
def test_a_text_field_takes_its_placeholder_without_the_example_prefix(placeholder: str) -> None:
    region = CredentialField(
        name="region", label="Region", input=FieldInput.TEXT, placeholder=placeholder
    )

    credential = key_credential(_two_secret_spec(region), "id-1:secret-1")

    assert credential.values == {"access_id": "id-1", "secret": "secret-1", "region": "us-east-1"}


@pytest.mark.parametrize("placeholder", [None, "", "e.g."])
def test_a_text_field_with_no_example_takes_the_key_itself(placeholder: str | None) -> None:
    region = CredentialField(
        name="region", label="Region", input=FieldInput.TEXT, placeholder=placeholder
    )

    credential = key_credential(_two_secret_spec(region), "id-1:secret-1")

    assert credential.values["region"] == "id-1:secret-1"


def test_a_key_with_too_few_parts_says_how_many_it_needs() -> None:
    with pytest.raises(ValueError, match=r"^the key needs 2 parts joined by ':'$"):
        key_credential(_two_secret_spec(), "only-one")


def test_a_connector_without_a_key_method_cannot_be_given_one() -> None:
    cli = make_connector_spec("cli_login")
    login_only = cli.model_copy(update={"auth": [cli.cli_login]})

    with pytest.raises(ValueError, match=r"^this connector takes no key$"):
        key_credential(login_only, "k")
    with pytest.raises(ValueError, match=r"^this connector takes no key$"):
        bad_credential(login_only, BAD_KEY)


def test_the_made_up_key_fills_every_secret_field() -> None:
    credential = bad_credential(_two_secret_spec(), BAD_KEY)

    assert credential.values == {"access_id": BAD_KEY, "secret": BAD_KEY}


async def test_the_made_up_key_runs_the_specs_verify_args_on_the_runner_it_was_given() -> None:
    runner = MagicMock()
    run = AsyncMock(return_value=_result(CallFailure.AUTH))

    with patch(f"{MODULE}.run_with_credential", run):
        await probe_bad_key(RESEND, runner=runner)

    run.assert_awaited_once_with(
        RESEND, RESEND.verify.args, key_credential(RESEND, BAD_KEY), runner=runner
    )


async def test_a_verify_call_that_needs_no_key_is_told_what_to_verify_with() -> None:
    problem, _ = await _check(RESEND, _result(None, stdout="HTTP 200 ok"))

    assert problem == (
        "The verify call succeeded with a made-up key, so it never uses the credential. "
        "Verify with an endpoint or command that reads the user's own account "
        "(a /me, whoami or list call that needs the key)."
    )


async def test_a_failed_install_names_what_to_fix_in_full() -> None:
    problem, _ = await _check(
        RESEND,
        _result(CallFailure.INSTALL, stderr="sha256   mismatch", outcome=RunOutcome.INSTALL_FAILED),
    )

    assert problem == (
        "The verify call install failed: sha256 mismatch. "
        "Fix the package names, versions or urls; "
        "a package too heavy to install within the install limit needs another route, "
        "such as the provider's REST API."
    )


async def test_a_verify_call_refused_for_another_reason_names_what_to_fix_in_full() -> None:
    problem, _ = await _check(RESEND, _result(CallFailure.EXIT, stdout="HTTP 400 missing body"))

    assert problem == (
        "The verify call failed with a made-up key, but not as an auth refusal: "
        "HTTP 400 missing body. "
        "Fix the verify args or the key bindings so a wrong key is refused as 401/403 "
        "(a malformed config, a missing body or a bad path fail first, and so would a real key)."
    )


async def test_an_inconclusive_check_is_logged_with_how_the_run_ended() -> None:
    run = AsyncMock(side_effect=[_result(CallFailure.TIMEOUT, outcome=RunOutcome.TIMEOUT)])
    with patch(f"{MODULE}.run_with_credential", run), patch(f"{MODULE}.log") as log:
        await verify_problem(RESEND)

    log.warning.assert_called_once_with(
        "[INTEGRATION] Connector self-check inconclusive", outcome=RunOutcome.TIMEOUT
    )


def test_the_made_up_key_is_tried_against_the_providers_own_host_not_a_made_up_one() -> None:
    spec = make_connector_spec("rest_hosted", allowed_hosts=["*.gitlab.com", "gitlab.com"])

    assert bad_credential(spec, BAD_KEY).values == {"host": "gitlab.com", "token": BAD_KEY}


def test_with_only_wildcard_hosts_the_host_field_keeps_its_placeholder() -> None:
    spec = make_connector_spec("cli_hosted", allowed_hosts=["*.gitlab.com"])
    key = spec.model_dump()["auth"][0]
    key["fields"][0]["placeholder"] = "e.g. gitlab.example.com"
    spec = make_connector_spec("cli_hosted", allowed_hosts=["*.gitlab.com"], auth=[key])

    assert bad_credential(spec, BAD_KEY).values["host"] == "gitlab.example.com"


async def test_a_host_field_with_no_host_to_verify_against_is_the_agents_to_fix() -> None:
    refused = InvalidConnectorKeyError("'x' isn't a host GAIA can use")

    problem, _ = await _check(make_connector_spec("rest_hosted"), refused)

    assert problem == (
        "The verify call has no host to run against: 'x' isn't a host GAIA can use. With "
        "host_field, list the provider's own cloud host in allowed_hosts, which GAIA verifies against."
    )


async def test_the_self_check_runs_as_the_drafting_user() -> None:
    run = AsyncMock(return_value=_result(CallFailure.AUTH))
    with patch(f"{MODULE}.run_with_credential", run), patch(f"{MODULE}.log"):
        await verify_problem(RESEND, "507f1f77bcf86cd799439011")
        await verify_problem(RESEND)

    assert [call.kwargs for call in run.await_args_list] == [
        {"user_id": "507f1f77bcf86cd799439011"},
        {"user_id": None},
    ]
