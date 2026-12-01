"""Check a drafted connector's verify call: it names an account, and it needs its key.

The key is proven by running the call once with a made-up one.
"""

import re

from app.constants.log_tags import LogTag
from app.models.connector_auth import (
    CredentialField,
    FieldInput,
    InvalidConnectorKeyError,
    KeyAuth,
)
from app.models.connector_credentials import (
    CliLoginCredential,
    ConnectorCredential,
    KeyCredential,
)
from app.models.connector_models import ConnectorSpec, IdentityExtractor
from app.services.connectors.commands import InvalidConnectorCallError, plan_call
from app.services.connectors.runner import ConnectorRunner
from app.services.connectors.selection import ConnectorRunnerUnavailableError
from app.services.connectors.service import CallFailure, ConnectorCallResult, run_with_credential
from shared.py.wide_events import log

# Never a real key: the provider must refuse it, and GAIA must read the refusal as an auth failure.
BAD_KEY = "gaia_conformance_bad_key_0123456789abcdef"
_DETAIL_CHARS = 300
_MADE_UP_KEY = "a made-up key"
_NO_SIGN_IN = "no sign-in"
# Words a JSON key uses for an amount, never for whose account it is.
_NUMBER_KEY_WORDS = ("credit", "balance", "count", "total", "remaining", "usage", "quota", "limit")
# A capture group of digits alone: (\d+), ([0-9]+).
_DIGITS_GROUP = re.compile(r"\((?:\\d|\[0-9\])[+*]\)")


def _key_method(spec: ConnectorSpec) -> KeyAuth:
    if spec.key is None:
        raise ValueError("this connector takes no key")
    return spec.key


def _secret_fields(method: KeyAuth) -> list[CredentialField]:
    return [f for f in method.fields if f.input is not FieldInput.TEXT]


def key_credential(spec: ConnectorSpec, key: str) -> KeyCredential:
    """Fill the spec's key fields from one value: secret fields joined by ':', text fields their placeholder."""
    method = _key_method(spec)
    secrets = _secret_fields(method)
    parts = key.split(":", len(secrets) - 1)
    if len(parts) != len(secrets):
        raise ValueError(f"the key needs {len(secrets)} parts joined by ':'")
    values = dict(
        zip((f.name for f in secrets), parts, strict=True)  # pragma: no mutate — lengths match
    )
    for text in (f for f in method.fields if f.input is FieldInput.TEXT):
        values[text.name] = _example_value(text.placeholder) or key
    if method.host_field is not None and (hosted := _provider_host(spec)) is not None:
        values[method.host_field] = hosted
    return KeyCredential(values=values)


def _provider_host(spec: ConnectorSpec) -> str | None:
    """Return the provider's own host to stand in for a user's: the first allowed host that is one name."""
    return next((host for host in spec.allowed_hosts if not host.startswith("*")), None)


def _example_value(placeholder: str | None) -> str | None:
    """Read a text field's placeholder as a value, dropping the leading "e.g." drafters write."""
    if not placeholder:
        return None
    return placeholder.removeprefix("e.g.").removeprefix("eg.").strip() or None


def bad_credential(spec: ConnectorSpec, bad_key: str) -> KeyCredential:
    """Repeat a never-issued key once per secret field, in key_credential's ':' form."""
    count = len(_secret_fields(_key_method(spec)))
    return key_credential(spec, ":".join([bad_key] * count))


async def probe_bad_key(
    spec: ConnectorSpec, runner: ConnectorRunner | None = None, bad_key: str = BAD_KEY
) -> ConnectorCallResult:
    """Run the verify call with a key the provider has never issued."""
    return await run_with_credential(
        spec, spec.verify.args, bad_credential(spec, bad_key), runner=runner
    )


def _identity_problem(identity: IdentityExtractor) -> str | None:
    """Name an identity that reads a number (a balance, credits, a count) instead of the account."""
    if identity.json_path is not None:
        named = identity.json_path.rpartition(".")[2]
        if not any(word in named.casefold() for word in _NUMBER_KEY_WORDS):
            return None
        read = f'json_path "{identity.json_path}"'
    elif identity.regex is not None and _DIGITS_GROUP.search(identity.regex):
        read = f'regex "{identity.regex}"'
    else:
        return None
    return (
        f"verify.identity {read} reads a number, not the account. Point it at an account "
        "label the verify output carries: an email, login, org or team name, or domain. If the "
        "output names no account, leave identity out."
    )


def _detail(result: ConnectorCallResult) -> str:
    return " ".join((result.stderr or result.stdout).split())[-_DETAIL_CHARS:]


def _verdict(result: ConnectorCallResult, tried: str) -> str | None:
    """Name what is wrong with a verify call that was not refused as auth; None when it was."""
    if result.failure is None:
        return (
            f"succeeded with {tried}, so it never uses the credential. Verify with "
            "an endpoint or command that reads the user's own account (a /me, whoami or "
            "list call that needs the key)."
        )
    match result.failure:
        case CallFailure.INSTALL:
            return (
                f"install failed: {_detail(result)}. Fix the package names, versions or urls; "
                "a package too heavy to install within the install limit needs another route, "
                "such as the provider's REST API."
            )
        case CallFailure.TIMEOUT | CallFailure.RUNNER:
            log.warning(
                f"{LogTag.INTEGRATION} Connector self-check inconclusive", outcome=result.outcome
            )
        case CallFailure.EXIT:
            return (
                f"failed with {tried}, but not as an auth refusal: {_detail(result)}. "
                "Fix the verify args or the key bindings so a wrong key is refused as 401/403 "
                "(a malformed config, a missing body or a bad path fail first, and so would a real key)."
            )
    return None


async def verify_problem(spec: ConnectorSpec, user_id: str | None = None) -> str | None:
    """Run the verify call once with a made-up key (or no sign-in); return what the drafter must fix, or None.

    None also when the check could not run (no sandbox, a runner that never started).
    The run is the drafting user's: it takes one of their runner slots and its seconds.
    """
    try:
        plan_call(spec, spec.verify.args)
    except InvalidConnectorCallError as error:
        return f"verify.args is not a valid call: {error}."
    if (problem := _identity_problem(spec.verify.identity)) is not None:
        return problem
    credential: ConnectorCredential
    if spec.key is not None:
        credential, tried = bad_credential(spec, BAD_KEY), _MADE_UP_KEY
    else:
        credential, tried = CliLoginCredential(files={}), _NO_SIGN_IN
    try:
        result = await run_with_credential(spec, spec.verify.args, credential, user_id=user_id)
    except InvalidConnectorKeyError as error:
        return (
            f"The verify call has no host to run against: {error}. With host_field, list the "
            "provider's own cloud host in allowed_hosts, which GAIA verifies against."
        )
    except ConnectorRunnerUnavailableError:
        log.warning(f"{LogTag.INTEGRATION} Connector self-check skipped: no sandbox to run it in")
        log.set_ns("connector", self_check="skipped_no_runner")
        return None
    log.set_ns("connector", self_check=result.failure or "accepted")
    problem = _verdict(result, tried)
    return None if problem is None else f"The verify call {problem}"
