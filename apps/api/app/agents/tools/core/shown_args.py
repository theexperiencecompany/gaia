"""A tool call's arguments as anything outside the run shows them: credentials masked.

The one owner of that rule, read by the tool card (web, bots, conversation
history) and the run record. browser_open's secrets are masked value by value,
their sites kept. Every text a browser_act type step carries is masked: the card
is built before the step runs, when whether its field is a password is not yet
known, and the step's own card shows the text with secrets and passwords masked.
"""

from __future__ import annotations

from collections.abc import Mapping

from app.constants.browser import JEV_SECRET_MASK
from app.constants.browser_native import NativeBrowserTool

_TYPE_STEP = "type"


def _masked_secrets(secrets: object) -> object:
    if not isinstance(secrets, Mapping):
        return secrets
    return {
        name: {**secret, "value": JEV_SECRET_MASK}
        if isinstance(secret, Mapping)
        else JEV_SECRET_MASK
        for name, secret in secrets.items()
    }


def _masked_steps(steps: object) -> object:
    if not isinstance(steps, list):
        return steps
    return [
        {**step, "text": JEV_SECRET_MASK}
        if isinstance(step, Mapping) and step.get("action") == _TYPE_STEP and "text" in step
        else step
        for step in steps
    ]


def shown_tool_args(tool_name: str, args: Mapping[str, object]) -> dict[str, object]:
    """Return args as a card or record may show them, with every credential the call carries masked."""
    if tool_name == NativeBrowserTool.OPEN and "secrets" in args:
        return {**args, "secrets": _masked_secrets(args["secrets"])}
    if tool_name == NativeBrowserTool.ACT and "steps" in args:
        return {**args, "steps": _masked_steps(args["steps"])}
    return dict(args)
