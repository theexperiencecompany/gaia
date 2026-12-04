"""A tool call's arguments as anything outside the run shows them: credentials masked.

The one owner of that rule, read by the tool card (web, bots, conversation
history) and the run record. It goes by what an argument holds, never by which
tool takes it: a map of BrowserSecret has its values masked, their sites kept, and
each of those values is masked wherever else the call repeats it (a task, a goal).
Every text a typing step carries is masked whole: the card is built before the step
runs, when whether its field is a password is not yet known, and the step's own
card shows the text with secrets and passwords masked. Every other text of every
step (a url, an option) has the call's secret values masked. A secret map or a
step list that does not parse is masked whole: what it holds cannot be told apart. An
execute-proxied call is masked inside its data.
"""

from __future__ import annotations

from collections.abc import Mapping

from pydantic import TypeAdapter, ValidationError

from app.agents.tools.execute.unwrap import unwrap_execute_call
from app.constants.browser import SECRET_MASK
from app.schemas.browser import BrowserSecret
from app.services.browser.secrets import RunSecrets
from app.services.browser.steps import BrowserStep, Type

_SECRETS: TypeAdapter[dict[str, BrowserSecret]] = TypeAdapter(dict[str, BrowserSecret])
_STEPS: TypeAdapter[list[BrowserStep]] = TypeAdapter(list[BrowserStep])
#: The field every BrowserSecret carries its credential in.
_SECRET_VALUE = "value"  # nosec B105 -- a field name, not a credential
#: The step field naming its kind, and the typing step's field holding its text.
_STEP_ACTION = "action"
_TYPED_TEXT = "text"
#: The execute proxy's argument carrying the real call's arguments.
_EXECUTE_DATA = "data"


def _is_secret_map(value: object) -> bool:
    return (
        isinstance(value, Mapping)
        and bool(value)
        and all(isinstance(entry, Mapping) and _SECRET_VALUE in entry for entry in value.values())
    )


def _is_step_list(value: object) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and all(isinstance(step, Mapping) and _STEP_ACTION in step for step in value)
    )


def _secrets_of(args: Mapping[str, object]) -> dict[str, BrowserSecret]:
    """Return every credential the call carries in a secret map that parses."""
    found: dict[str, BrowserSecret] = {}
    for value in args.values():
        if _is_secret_map(value):
            try:
                found |= _SECRETS.validate_python(value)
            except ValidationError:
                continue  # masked whole by _masked; it names no value to mask elsewhere
    return found


def _masked_secrets(raw: object) -> object:
    try:
        secrets = _SECRETS.validate_python(raw)
    except ValidationError:
        return SECRET_MASK
    masked = {
        name: secret.model_copy(update={"value": SECRET_MASK}) for name, secret in secrets.items()
    }
    return _SECRETS.dump_python(masked)


def _masked_steps(raw: object, secrets: RunSecrets) -> object:
    try:
        steps = _STEPS.validate_python(raw)
    except ValidationError:
        return SECRET_MASK
    return _STEPS.dump_python([_masked_step(step, secrets) for step in steps])


def _masked_step(step: BrowserStep, secrets: RunSecrets) -> BrowserStep:
    if isinstance(step, Type):
        return step.model_copy(update={_TYPED_TEXT: SECRET_MASK})
    texts = {
        name: secrets.mask(value)
        for name, value in step
        if isinstance(value, str) and name != _STEP_ACTION
    }
    return step.model_copy(update=texts)


def _masked(value: object, secrets: RunSecrets) -> object:
    if _is_secret_map(value):
        return _masked_secrets(value)
    if _is_step_list(value):
        return _masked_steps(value, secrets)
    return secrets.mask(value) if isinstance(value, str) else value


def shown_args(args: Mapping[str, object]) -> dict[str, object]:
    """Return a real tool's args as a card or record may show them, every credential masked."""
    secrets = RunSecrets(_secrets_of(args))
    return {name: _masked(value, secrets) for name, value in args.items()}


def shown_tool_args(tool_name: str, args: Mapping[str, object]) -> dict[str, object]:
    """Return a call's args, seen through the execute proxy, with every credential masked."""
    real_name, real_args = unwrap_execute_call(tool_name, dict(args))
    if real_name != tool_name:
        return {**args, _EXECUTE_DATA: shown_args(real_args)}
    return shown_args(args)
