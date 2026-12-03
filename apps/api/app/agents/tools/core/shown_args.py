"""A tool call's arguments as anything outside the run shows them: credentials masked.

The one owner of that rule, read by the tool card (web, bots, conversation
history) and the run record. browser_open's secrets are masked value by value,
their sites kept. Every text a browser_act type step carries is masked: the card
is built before the step runs, when whether its field is a password is not yet
known, and the step's own card shows the text with secrets and passwords masked.
Arguments that do not parse as the tool's own types are masked whole: what they
hold cannot be told apart.
"""

from __future__ import annotations

from collections.abc import Mapping

from pydantic import TypeAdapter, ValidationError

from app.constants.browser import JEV_SECRET_MASK
from app.constants.browser_native import NativeBrowserTool
from app.schemas.browser import BrowserTaskSecret
from app.services.browser.native.steps import BrowserStep, Type

_SECRETS: TypeAdapter[dict[str, BrowserTaskSecret]] = TypeAdapter(dict[str, BrowserTaskSecret])
_STEPS: TypeAdapter[list[BrowserStep]] = TypeAdapter(list[BrowserStep])
#: The argument each browser tool carries credentials in.
_SECRETS_ARG, _STEPS_ARG = "secrets", "steps"


def _masked_secrets(raw: object) -> object:
    try:
        secrets = _SECRETS.validate_python(raw)
    except ValidationError:
        return JEV_SECRET_MASK
    masked = {
        name: secret.model_copy(update={"value": JEV_SECRET_MASK})
        for name, secret in secrets.items()
    }
    return _SECRETS.dump_python(masked)


def _masked_steps(raw: object) -> object:
    try:
        steps = _STEPS.validate_python(raw)
    except ValidationError:
        return JEV_SECRET_MASK
    masked = [
        step.model_copy(update={"text": JEV_SECRET_MASK}) if isinstance(step, Type) else step
        for step in steps
    ]
    return _STEPS.dump_python(masked)


def shown_tool_args(tool_name: str, args: Mapping[str, object]) -> dict[str, object]:
    """Return args as a card or record may show them, with every credential the call carries masked."""
    shown = dict(args)
    if tool_name == NativeBrowserTool.OPEN and shown.get(_SECRETS_ARG) is not None:
        shown[_SECRETS_ARG] = _masked_secrets(shown[_SECRETS_ARG])
    if tool_name == NativeBrowserTool.ACT and _STEPS_ARG in shown:
        shown[_STEPS_ARG] = _masked_steps(shown[_STEPS_ARG])
    return shown
