"""Run one call against a user's connector: credential in, scrubbed and bounded output out."""

from dataclasses import dataclass
from enum import StrEnum
import re

from app.constants.connectors import (
    CONNECTOR_CALL_TIMEOUT_SECONDS,
    CONNECTOR_SECRET_PLACEHOLDER,
    CONNECTOR_STDERR_HEAD_BYTES,
    CONNECTOR_STDERR_TAIL_BYTES,
    CONNECTOR_STDOUT_HEAD_BYTES,
    CONNECTOR_STDOUT_TAIL_BYTES,
)
from app.constants.log_tags import LogTag
from app.db.repositories.user_integrations import user_integration_repository
from app.models.connector_models import ConnectorSpec, RestConnectorSpec
from app.services.connectors.commands import CallPlan, plan_call
from app.services.connectors.install import install_hosts
from app.services.connectors.runner import RunnerFile, RunOutcome, RunRequest, RunResult
from app.services.connectors.scripts.gaia_rest import (
    AUTH_HEADER_ENV,
    AUTH_QUERY_ENV,
    AUTH_TEMPLATE_ENV,
    BASE_URL_ENV,
    SECRET_ENV,
)
from app.services.connectors.scrub import scrub, secret_pattern
from app.services.connectors.selection import get_connector_runner
from app.services.integrations.integration_resolver import (
    IntegrationResolver,
    ResolvedIntegration,
)
from app.services.mcp.mcp_token_store import MCPTokenStore
from app.utils.output_limiter import truncate_head_tail
from shared.py.wide_events import log

# What a CLI or API prints when the key itself is refused, as opposed to a missing permission.
_AUTH_FAILURE_RE = re.compile(
    r"\bHTTP 401\b|\b401 Unauthorized\b|\bError code: 401\b|\bstatus(_code)?[ :=]+401\b"
    r"|bad credentials|invalid (api[ _-]?)?(key|token)|AuthenticationError"
    r"|(token|key) (is |has )?(invalid|expired|been revoked|revoked)"
    r"|authentication (failed|required)|not logged in|unauthenticated|incorrect api key",
    re.IGNORECASE,
)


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


def spec_is_trusted(integration: ResolvedIntegration, user_id: str | None) -> bool:
    """Say whether the user wrote the spec, so its read list and notes may steer their agent."""
    return user_id is not None and integration.created_by == user_id


async def load_connector(
    user_id: str, connector_id: str
) -> tuple[ResolvedIntegration, ConnectorSpec]:
    """Return the connector and its spec when the user owns it or it is published."""
    integration = await IntegrationResolver.resolve(connector_id)
    if (
        integration is None
        or integration.connector_config is None
        or (integration.created_by != user_id and not integration.is_public)
    ):
        raise ConnectorNotFoundError(connector_id)
    return integration, integration.connector_config


async def connection_approves(user_id: str, connector_id: str, spec: ConnectorSpec) -> bool:
    """Say whether the user's connect is live and approved this exact spec.

    False means the connect card asks: never connected, disconnected, or the spec changed since.
    """
    record = await user_integration_repository.get_for_user(user_id, connector_id)
    return record is not None and record.approves_connector(spec.trust_fingerprint())


async def approved_secret(user_id: str, connector_id: str, spec: ConnectorSpec) -> str | None:
    """Return the user's key when their connect approved this exact spec, else None."""
    if not await connection_approves(user_id, connector_id, spec):
        return None
    return await MCPTokenStore(user_id).get_bearer_token(connector_id)


def _secret_bindings(
    spec: ConnectorSpec, secret: str
) -> tuple[dict[str, str], tuple[RunnerFile, ...]]:
    if isinstance(spec, RestConnectorSpec):
        env = {
            BASE_URL_ENV: spec.rest.base_url,
            SECRET_ENV: secret,
            AUTH_TEMPLATE_ENV: spec.rest.auth_template,
        }
        if spec.rest.auth_header is not None:
            env[AUTH_HEADER_ENV] = spec.rest.auth_header
        if spec.rest.auth_query_param is not None:
            env[AUTH_QUERY_ENV] = spec.rest.auth_query_param
        return env, ()
    env = dict.fromkeys(spec.credential.env, secret)
    files = tuple(
        RunnerFile(path=f.path, content=f.template.replace(CONNECTOR_SECRET_PLACEHOLDER, secret))
        for f in spec.credential.files
    )
    return env, files


def build_run_request(spec: ConnectorSpec, plan: CallPlan, secret: str) -> RunRequest:
    """Bind the secret where the spec says and bound the call to the spec's hosts."""
    env, files = _secret_bindings(spec, secret)
    return RunRequest(
        install=tuple(spec.install),
        install_hosts=install_hosts(spec.install),
        call_hosts=tuple(spec.allowed_hosts),
        argv=plan.argv,
        timeout_seconds=CONNECTOR_CALL_TIMEOUT_SECONDS,
        env=env,
        files=files,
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
            if _AUTH_FAILURE_RE.search(result.stderr) or _AUTH_FAILURE_RE.search(
                result.stdout[:CONNECTOR_STDOUT_HEAD_BYTES]
            ):
                return CallFailure.AUTH
            return CallFailure.EXIT


async def run_with_secret(spec: ConnectorSpec, args: list[str], secret: str) -> ConnectorCallResult:
    """Run one call in a fresh runner and return its output with the secret scrubbed out."""
    plan = plan_call(spec, args)
    runner = await get_connector_runner()
    result = await runner.run(build_run_request(spec, plan, secret))
    pattern = secret_pattern([secret])
    stdout = scrub(result.stdout, pattern)
    stderr = scrub(result.stderr, pattern)
    failure = classify_failure(result)
    log.set_ns(
        "connector",
        kind=spec.kind,
        outcome=result.outcome,
        exit_code=result.exit_code,
        failure=failure,
        duration_ms=result.duration_ms,
        output_capped=result.output_capped,
        stdout_bytes=len(result.stdout),
    )
    if failure in (CallFailure.INSTALL, CallFailure.RUNNER):
        log.warning(f"{LogTag.INTEGRATION} Connector call never ran", failure=failure)
    return ConnectorCallResult(
        outcome=result.outcome,
        is_write=plan.is_write,
        exit_code=result.exit_code,
        stdout=truncate_head_tail(stdout, CONNECTOR_STDOUT_HEAD_BYTES, CONNECTOR_STDOUT_TAIL_BYTES),
        stderr=truncate_head_tail(stderr, CONNECTOR_STDERR_HEAD_BYTES, CONNECTOR_STDERR_TAIL_BYTES),
        failure=failure,
        output_capped=result.output_capped,
        duration_ms=result.duration_ms,
    )
