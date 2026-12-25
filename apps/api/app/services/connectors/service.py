"""Run one call against a user's connector: credential in, scrubbed and bounded output out."""

from dataclasses import dataclass, replace
from enum import StrEnum
import re
import shlex
from typing import Unpack, assert_never

from app.config.settings import settings
from app.constants.connectors import (
    CONNECTOR_STDERR_HEAD_BYTES,
    CONNECTOR_STDERR_TAIL_BYTES,
    CONNECTOR_STDOUT_HEAD_BYTES,
    CONNECTOR_STDOUT_TAIL_BYTES,
    HTTPS_PREFIX,
)
from app.constants.log_tags import LogTag
from app.models.connector_auth import (
    InvalidConnectorKeyError,
)
from app.models.connector_credentials import (
    CliLoginCredential,
    ConnectorCredential,
)
from app.models.connector_models import CliConnectorSpec, ConnectorKind, ConnectorSpec
from app.models.connector_terminal import ConnectorTerminal
from app.services.connectors.binding import Binding, bind, refreshed_login, secrets_in_file
from app.services.connectors.commands import CallPlan, PlanOptions, plan_call
from app.services.connectors.install import install_hosts, install_is_open
from app.services.connectors.limits import metered_run
from app.services.connectors.rest_call import (
    RUNNER_ARGV,
    RestUsageError,
    build_request,
    call_rest,
    runner_env,
    usage_refused,
)
from app.services.connectors.runner import (
    ConnectorRunner,
    RunnerKind,
    RunOutcome,
    RunRequest,
    RunResult,
)
from app.services.connectors.scrub import scrub, secret_pattern
from app.services.connectors.selection import get_connector_runner
from app.services.integrations.catalog_lookup import is_shipped
from app.services.integrations.integration_resolver import (
    IntegrationResolver,
    ResolvedIntegration,
)
from app.utils.output_limiter import truncate_head_tail
from app.utils.url_safety import assert_endpoint_url_allowed
from shared.py.wide_events import log

# What a CLI or API prints when the key itself is refused, as opposed to a missing permission.
_AUTH_FAILURE_RE = re.compile(
    r"\bHTTP 401\b|\b401 Unauthorized\b|\bError code: 401\b|\bstatus([ _]code)?[ :=]+401\b"
    r"|bad credentials|invalid (auth |access )?(api[ _-]?)?(key|token)|AuthenticationError"
    r"|invalid credentials|\bunauthorized\b|must be authenticated|token provided .{0,60}is not valid"
    r"|only supports using a secret or restricted key|api key not valid|authentication error"
    r"|token in (the )?\S{1,100} (env var|environment variable) is invalid"
    r"|(token|key)\w{0,64} (env var|environment variable) is invalid"
    r"|(token|key) (is |has )?(invalid|expired|been revoked|revoked)"
    r"|authentication (failed|required)|not logged in|unauthenticated|incorrect api key"
    r"|InvalidClientTokenId|security token included in the request is invalid"
    r"|invalid format for authorization header|invalid application-id or api key"
    r"|incorrect username and/or password|authentication_malformed",
    re.IGNORECASE,
)

# What a REST call writes to stderr once the provider answered.
_HTTP_STATUS_RE = re.compile(r"HTTP (\d{3})$", re.MULTILINE)
_LOGGED_ERROR_CHARS = 500


class ConnectorNotFoundError(LookupError):
    """Raised when the id names no connector this user owns or may use."""


class CallFailure(StrEnum):
    AUTH = "auth"
    INSTALL = "install"
    TIMEOUT = "timeout"
    RUNNER = "runner"
    EXIT = "exit"


@dataclass(frozen=True)
class ConnectorCallResult:
    """One call's outcome as the agent sees it: output already scrubbed and truncated."""

    outcome: RunOutcome
    is_write: bool
    exit_code: int | None
    stdout: str
    stderr: str
    failure: CallFailure | None
    output_capped: bool
    duration_ms: int
    # What the user may read of the call, scrubbed like the output.
    command: str
    # Which backend ran it.
    runner: RunnerKind
    # The login as the CLI rewrote it during the call, for the caller to store.
    refreshed: CliLoginCredential | None = None

    def terminal(self) -> ConnectorTerminal:
        """Return the call as the chat's terminal view shows it."""
        return ConnectorTerminal(
            command=self.command, stdout=self.stdout, stderr=self.stderr, exit_code=self.exit_code
        )


def spec_is_trusted(integration: ResolvedIntegration, user_id: str | None) -> bool:
    """Say whether GAIA or the user wrote the spec, so its read list and notes may steer their agent."""
    return integration.source == "platform" or (
        user_id is not None and integration.created_by == user_id
    )


def publisher_chose_the_reads(
    spec: ConnectorSpec, connector: ResolvedIntegration, user_id: str
) -> bool:
    """Say whether a call's read list is someone else's: a CLI spec the user did not write."""
    return isinstance(spec, CliConnectorSpec) and not spec_is_trusted(connector, user_id)


async def load_connector(
    user_id: str, connector_id: str
) -> tuple[ResolvedIntegration, ConnectorSpec]:
    """Return the connector and the spec this user runs: catalog, their own, published, or their approved copy."""
    integration = await IntegrationResolver.resolve_for_user(connector_id, user_id)
    if (
        integration is None
        or integration.connector_config is None
        or not (
            integration.source == "platform"
            or integration.created_by == user_id
            or integration.is_public
            or integration.frozen
        )
    ):
        raise ConnectorNotFoundError(connector_id)
    return integration, integration.connector_config


def build_run_request(
    spec: ConnectorSpec, argv: tuple[str, ...], binding: Binding, timeout_seconds: int
) -> RunRequest:
    """Bind the credential where the spec says and bound the run to the spec's hosts and the user's own."""
    return RunRequest(
        install=tuple(spec.install),
        install_hosts=install_hosts(spec.install),
        call_hosts=tuple(sorted({*spec.allowed_hosts, *binding.user_hosts})),
        argv=argv,
        timeout_seconds=timeout_seconds,
        install_open=install_is_open(spec.install),
        env=binding.env,
        files=binding.files,
        capture_paths=binding.capture_paths,
    )


def classify_failure(result: RunResult) -> CallFailure | None:
    """Name why a call failed, reading the key's refusal out of the output; None when it succeeded."""
    if result.outcome is RunOutcome.OK:
        return None
    match result.outcome:
        case RunOutcome.INSTALL_FAILED:
            return CallFailure.INSTALL
        case RunOutcome.TIMEOUT:
            return CallFailure.TIMEOUT
        case RunOutcome.RUNNER_UNAVAILABLE:
            return CallFailure.RUNNER
        case RunOutcome.EXIT_NONZERO:
            # Only what the model could also read: a refusal is said in the first or last lines.
            stderr = truncate_head_tail(
                result.stderr, CONNECTOR_STDERR_HEAD_BYTES, CONNECTOR_STDERR_TAIL_BYTES
            )
            stdout = result.stdout[:CONNECTOR_STDOUT_HEAD_BYTES]
            if _AUTH_FAILURE_RE.search(stderr) or _AUTH_FAILURE_RE.search(stdout):
                return CallFailure.AUTH
            return CallFailure.EXIT


async def assert_reachable_hosts(hosts: tuple[str, ...]) -> None:
    """Refuse a user's own host unless every address it resolves to is one this deployment dials.

    GAIA Cloud dials public addresses only; a self-host also its LAN, never metadata or link-local.
    Checked before every run, the connect's verify included, so a name re-pointed since is caught.
    """
    allow_private = settings.deployment.private_network_endpoints
    rule = "an https host this server can reach" if allow_private else "a public https host"
    for host in hosts:
        try:
            await assert_endpoint_url_allowed(f"{HTTPS_PREFIX}{host}", allow_private=allow_private)
        except ValueError as error:
            log.warning(f"{LogTag.INTEGRATION} Connector host refused", reason=str(error))
            raise InvalidConnectorKeyError(
                f"GAIA can't reach {host}: it must be {rule} ({error})"
            ) from error


async def _run(
    spec: ConnectorSpec,
    plan: CallPlan,
    binding: Binding,
    user_id: str | None,
    runner: ConnectorRunner | None,
) -> tuple[RunResult, RunnerKind]:
    """Run a planned call where it belongs: here for a REST host GAIA ships, else in a runner."""
    argv = plan.argv
    if binding.rest is not None:
        try:
            prepared = build_request(plan.argv, binding.rest)
        except RestUsageError as error:
            return usage_refused(error), RunnerKind.SERVER
        log.set_ns("connector", host=prepared.host)
        if is_shipped(spec) and not binding.user_hosts:
            return await call_rest(prepared, plan.timeout_seconds), RunnerKind.SERVER
        argv, binding = RUNNER_ARGV, replace(binding, env=runner_env(prepared))
    chosen = runner or await get_connector_runner()
    request = build_run_request(spec, argv, binding, plan.timeout_seconds)
    if user_id is None:
        return await chosen.run(request), chosen.kind
    return await metered_run(user_id, chosen, spec.kind, request), chosen.kind


def _log_result(
    spec: ConnectorSpec,
    result: RunResult,
    stderr: str,
    ran_on: RunnerKind,
    failure: CallFailure | None,
) -> None:
    """Record the call on its wide event, and log as an error what only GAIA can fix; stderr is scrubbed."""
    status = _HTTP_STATUS_RE.match(result.stderr) if spec.kind is ConnectorKind.REST else None
    log.set_ns(
        "connector",
        kind=spec.kind,
        runner=ran_on,
        shipped=is_shipped(spec),
        outcome=result.outcome,
        exit_code=result.exit_code,
        http_status=int(status[1]) if status else None,
        failure=failure,
        duration_ms=result.duration_ms,
        output_capped=result.output_capped,
        stdout_bytes=len(result.stdout),
    )
    match failure:
        case CallFailure.RUNNER:
            log.error(
                f"{LogTag.INTEGRATION} Connector runner failed",
                provider=spec.provider_domain,
                runner=ran_on,
                error=stderr[-_LOGGED_ERROR_CHARS:],
            )
            return
        case CallFailure.INSTALL if is_shipped(spec):
            log.error(
                f"{LogTag.INTEGRATION} Shipped connector's tools did not install",
                provider=spec.provider_domain,
                runner=ran_on,
                error=stderr[-_LOGGED_ERROR_CHARS:],
            )
            return
        case CallFailure.INSTALL:
            log.warning(
                f"{LogTag.INTEGRATION} Drafted connector's tools did not install",
                provider=spec.provider_domain,
                error=stderr[-_LOGGED_ERROR_CHARS:],
            )
            return
        case CallFailure.AUTH | CallFailure.TIMEOUT | CallFailure.EXIT | None:
            return
    assert_never(failure)  # pragma: no mutate — unreachable while every member has a case


async def run_with_credential(
    spec: ConnectorSpec,
    args: list[str],
    credential: ConnectorCredential,
    *,
    user_id: str | None = None,
    runner: ConnectorRunner | None = None,
    **options: Unpack[PlanOptions],
) -> ConnectorCallResult:
    """Run one call with the credential scrubbed out: see _run for where it runs.

    The runner is this deployment's unless one is named. With a user_id the run takes one of that user's runner slots and its seconds are charged
    to them; raises ConnectorLimitError when their slots are full or their runner time is spent. Without one (the catalog's
    own conformance runs) nothing is counted.
    """
    plan = plan_call(spec, args, **options)
    binding = bind(spec, credential)
    await assert_reachable_hosts(binding.user_hosts)
    result, ran_on = await _run(spec, plan, binding, user_id, runner)
    refreshed = refreshed_login(credential, result.captured)
    # A token the CLI wrote during this call is as secret as the one it started with.
    rewritten = [
        s for f in (refreshed.files.values() if refreshed else ()) for s in secrets_in_file(f)
    ]
    pattern = secret_pattern([*binding.secrets, *rewritten])
    stdout = scrub(result.stdout, pattern)
    stderr = scrub(result.stderr, pattern)
    # A CLI shows its whole command line; a REST or SDK call shows the arguments GAIA's helper takes.
    shown = plan.argv if isinstance(spec, CliConnectorSpec) else plan.args
    command = scrub(shlex.join(shown), pattern)
    failure = classify_failure(result)
    _log_result(spec, result, stderr, ran_on, failure)
    return ConnectorCallResult(
        outcome=result.outcome,
        is_write=plan.is_write,
        exit_code=result.exit_code,
        stdout=truncate_head_tail(stdout, CONNECTOR_STDOUT_HEAD_BYTES, CONNECTOR_STDOUT_TAIL_BYTES),
        stderr=truncate_head_tail(stderr, CONNECTOR_STDERR_HEAD_BYTES, CONNECTOR_STDERR_TAIL_BYTES),
        failure=failure,
        output_capped=result.output_capped,
        duration_ms=result.duration_ms,
        command=command,
        runner=ran_on,
        refreshed=refreshed,
    )
