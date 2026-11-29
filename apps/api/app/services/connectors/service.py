"""Run one call against a user's connector: credential in, scrubbed and bounded output out."""

from dataclasses import dataclass
from enum import StrEnum
import re

from app.config.oauth_config import all_integrations
from app.constants.connectors import (
    CONNECTOR_CALL_TIMEOUT_SECONDS,
    CONNECTOR_SECRET_PASSWORD_PLACEHOLDER,
    CONNECTOR_SECRET_PLACEHOLDER,
    CONNECTOR_SECRET_USER_PLACEHOLDER,
    CONNECTOR_STDERR_HEAD_BYTES,
    CONNECTOR_STDERR_TAIL_BYTES,
    CONNECTOR_STDOUT_HEAD_BYTES,
    CONNECTOR_STDOUT_TAIL_BYTES,
)
from app.constants.log_tags import LogTag
from app.db.repositories.user_integrations import user_integration_repository
from app.models.connector_models import (
    ConnectorSpec,
    InvalidConnectorKeyError,
    RestConnectorSpec,
)
from app.models.oauth_models import OAuthIntegration
from app.services.connectors.commands import CallPlan, plan_call
from app.services.connectors.install import install_hosts
from app.services.connectors.runner import (
    ConnectorRunner,
    RunnerFile,
    RunOutcome,
    RunRequest,
    RunResult,
)
from app.services.connectors.scripts.gaia_rest import (
    ACCOUNT_HEADER_ENV,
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
    r"|bad credentials|invalid (auth |access )?(api[ _-]?)?(key|token)|AuthenticationError"
    r"|invalid credentials|\bunauthorized\b|must be authenticated|token provided .{0,60}is not valid"
    r"|only supports using a secret or restricted key|api key not valid|authentication error"
    r"|token in (the )?\S+ (env var|environment variable) is invalid"
    r"|(token|key) (is |has )?(invalid|expired|been revoked|revoked)"
    r"|authentication (failed|required)|not logged in|unauthenticated|incorrect api key"
    r"|InvalidClientTokenId|security token included in the request is invalid"
    r"|invalid format for authorization header|invalid application-id or api key",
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


def catalog_connectors_named(word: str) -> list[OAuthIntegration]:
    """Return the catalog connectors a guessed id means: "vercel" is vercel-cli, "stripe" both Stripe's."""
    word = word.lower().strip()
    return [
        i
        for i in all_integrations()
        if i.connector_config is not None
        and word in (i.id.split("-")[0], i.connector_config.provider_domain.split(".")[0])
    ]


def spec_is_trusted(integration: ResolvedIntegration, user_id: str | None) -> bool:
    """Say whether GAIA or the user wrote the spec, so its read list and notes may steer their agent."""
    return integration.source == "platform" or (
        user_id is not None and integration.created_by == user_id
    )


async def load_connector(
    user_id: str, connector_id: str
) -> tuple[ResolvedIntegration, ConnectorSpec]:
    """Return the connector and its spec when it is in the catalog, the user's own, or published."""
    integration = await IntegrationResolver.resolve(connector_id)
    if (
        integration is None
        or integration.connector_config is None
        or not (
            integration.source == "platform"
            or integration.created_by == user_id
            or integration.is_public
        )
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


_HALF_PLACEHOLDERS = (CONNECTOR_SECRET_USER_PLACEHOLDER, CONNECTOR_SECRET_PASSWORD_PLACEHOLDER)


def _secret_halves(secret: str) -> dict[str, str]:
    """Split a key pasted as ID:SECRET into the halves a template names; refuse one with no colon."""
    if ":" not in secret:
        raise InvalidConnectorKeyError(
            "paste the key as ID:SECRET, the account id before the colon"
        )
    user, _, password = secret.partition(":")
    return {
        CONNECTOR_SECRET_USER_PLACEHOLDER: user,
        CONNECTOR_SECRET_PASSWORD_PLACEHOLDER: password,
    }


def _takes_halves(template: str) -> bool:
    return any(placeholder in template for placeholder in _HALF_PLACEHOLDERS)


def _render_template(template: str, secret: str) -> str:
    if _takes_halves(template):
        for placeholder, half in _secret_halves(secret).items():
            template = template.replace(placeholder, half)
    return template.replace(CONNECTOR_SECRET_PLACEHOLDER, secret)


def bound_secrets(spec: ConnectorSpec, secret: str) -> list[str]:
    """Return every value of the secret a call holds: the whole key, plus each half a template takes."""
    rest_templates = [spec.rest.auth_template] if isinstance(spec, RestConnectorSpec) else []
    templates = " ".join(  # pragma: no mutate — only searched for placeholders, which hold no space
        [f.template for f in spec.credential.files] + rest_templates
    )
    if not _takes_halves(templates):
        return [secret]
    return [secret] + [
        half for placeholder, half in _secret_halves(secret).items() if placeholder in templates
    ]


def _secret_bindings(
    spec: ConnectorSpec, secret: str
) -> tuple[dict[str, str], tuple[RunnerFile, ...]]:
    if isinstance(spec, RestConnectorSpec):
        base_url = (
            spec.base_url(_secret_halves(secret)[CONNECTOR_SECRET_USER_PLACEHOLDER])
            if spec.rest.uses_account
            else spec.rest.base_url
        )
        env = {
            BASE_URL_ENV: base_url,
            SECRET_ENV: secret,
            AUTH_TEMPLATE_ENV: spec.rest.auth_template,
        }
        if spec.rest.auth_header is not None:
            env[AUTH_HEADER_ENV] = spec.rest.auth_header
        if spec.rest.auth_query_param is not None:
            env[AUTH_QUERY_ENV] = spec.rest.auth_query_param
        if spec.rest.account_header is not None:
            env[ACCOUNT_HEADER_ENV] = spec.rest.account_header
        return env, ()
    env = dict.fromkeys(spec.credential.env, secret)
    files = tuple(
        RunnerFile(path=f.path, content=_render_template(f.template, secret))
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


async def run_with_secret(
    spec: ConnectorSpec, args: list[str], secret: str, *, runner: ConnectorRunner | None = None
) -> ConnectorCallResult:
    """Run one call in a fresh runner (this deployment's, unless one is named) with the secret scrubbed out."""
    plan = plan_call(spec, args)
    chosen = runner or await get_connector_runner()
    result = await chosen.run(build_run_request(spec, plan, secret))
    pattern = secret_pattern(bound_secrets(spec, secret))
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
