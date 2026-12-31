"""What HIL should do about one tool call — before anything is asked, judged, or run.

This module answers two questions and nothing else, so the gate can stay about acting:

1. **Is this tool gated, and why?** is_gated — the user's per-tool override, else the
   destructive classification. This set is identical in both gating modes.
2. **What happens to the gated set, and why?** resolve_policy — ask (confirm with the
   user) or auto (let the intent judge decide). always_allow gates nothing the
   user did not set to "always ask" themselves.
"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
import enum
from typing import Final

from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.tools import BaseTool

from app.agents.tools.execute.resolver import resolve_tool
from app.constants.connectors import DEFINE_CONNECTOR_TOOL
from app.constants.hil import ALWAYS_ASK_TOOLS, GATE_COMPUTED_ARGUMENTS
from app.constants.log_tags import LogTag
from app.models.agent_config import AgentConfigurableView
from app.models.hil_models import HILPreferences
from app.services.hil.classification import tool_guard
from app.services.hil.connector_risk import ConnectorCall, replaces_connector
from app.services.hil.preferences import get_hil_preferences
from app.services.hil.tool_key import hil_call_key, mcp_tool_identity
from app.services.hil.utils import (
    WhyAsked,
    configurable_of,
    is_proxied,
    tool_of,
    unpack_tool_call,
)
from shared.py.approvals import HilAskReason, HilGuardSource
from shared.py.wide_events import log


@dataclass(frozen=True)
class PolicyAllow:
    """The call runs: nothing gates it."""


@dataclass(frozen=True)
class PolicyAuto:
    """The intent judge chooses between running the call and asking."""

    guarded_by: HilGuardSource


#: What the gate does with one call: allow it, ask (pause for the user, saying why), or auto.
CallPolicy = PolicyAllow | WhyAsked | PolicyAuto

_ALLOW = PolicyAllow()
_OVERRIDE_ASK = WhyAsked(HilAskReason.OVERRIDE, HilGuardSource.OVERRIDE)


@dataclass(frozen=True)
class PreferencesRead:
    """The user's preferences, or the fail-closed ones an unreadable store reads as.

    The fail-closed ones list no never-auto tools, so a reader of more than the mode checks readable.
    """

    prefs: HILPreferences
    readable: bool

    def ask_reason(self, reason: HilAskReason) -> HilAskReason:
        """Return reason when the preferences were read; asking on unread ones is their own reason."""
        return reason if self.readable else HilAskReason.PREFERENCES_UNREADABLE


# Fails closed, so no destructive call runs unasked while the store is down.
_UNREADABLE = PreferencesRead(HILPreferences(mode="always_ask"), readable=False)


class _AnyValue(enum.Enum):
    SENTINEL = enum.auto()


# Expected value meaning "the argument is present and truthy", whatever it is.
ANY_VALUE: Final = _AnyValue.SENTINEL

# A hit on every listed (arg -> value, or any of a frozenset) pair forces the ask: a disconnect,
# an arbitrary MCP server_url, or a gate-computed value that always asks or was unread (None).
ARGUMENT_GATED_TOOLS: dict[str, dict[str, object]] = {
    "manage_linked_account": {"action": "disconnect"},
    "connect_integration": {"server_url": ANY_VALUE},
    **{
        tool: {spec.argument: frozenset({*spec.always_asked, None})}
        for tool, spec in GATE_COMPUTED_ARGUMENTS.items()
    },
}


def _argument_matches(actual: object, expected: object) -> bool:
    if expected is ANY_VALUE:
        return bool(actual)
    if isinstance(expected, frozenset):
        return actual in expected
    return actual == expected


def _argument_hit(
    table: Mapping[str, Mapping[str, object]], tool_name: str, args: Mapping[str, object] | None
) -> bool:
    required = table.get(tool_name)
    if not required:
        return False
    given = args or {}
    return all(_argument_matches(given.get(key), value) for key, value in required.items())


def _forced_ask(tool_name: str, args: Mapping[str, object] | None) -> bool:
    """Whether the product marks this call to ask before the user's mode is even read."""
    return tool_name in ALWAYS_ASK_TOOLS or _argument_hit(ARGUMENT_GATED_TOOLS, tool_name, args)


def asks_every_time(
    tool_name: str, args: Mapping[str, object] | None, connector: ConnectorCall | None = None
) -> bool:
    """Whether this call asks in every mode, beyond any per-tool override's reach."""
    if _forced_ask(tool_name, args):
        return True
    # A define reaches the gate only when it would replace a connector, which always asks.
    if tool_name == DEFINE_CONNECTOR_TOOL:
        return True
    return connector is not None and connector.always_asks


async def gated_tool_object(
    request: ToolCallRequest, user_id: str, tool_name: str
) -> BaseTool | None:
    """Resolve the real BaseTool a classification should read, not the proxy.

    A direct call's request.tool is the tool; an execute-proxied call carries the
    proxy, so the real one is resolved by unwrapped name through dispatch's own
    resolver. Registry-only resolution missed MCP tools and un-materialized
    catalog slugs, letting the classifier guess from a bare name and un-gate it.
    """
    if not is_proxied(request):
        return tool_of(request)
    resolved = await resolve_tool(user_id, tool_name)
    return resolved.tool if resolved else None


async def resolved_tool_key(user_id: str, tool_name: str, args: Mapping[str, object]) -> str:
    """Return the HIL key of a call to the live tool a name resolves to, for callers without a request."""
    resolved = await resolve_tool(user_id, tool_name)
    return hil_call_key(tool_name, mcp_tool_identity(resolved.tool if resolved else None), args)


async def resolve_policy(
    request: ToolCallRequest, user_id: str, tool_name: str, connector: ConnectorCall | None = None
) -> CallPolicy:
    """Resolve the policy for a call the graph is about to run, reading the real tool behind a proxy.

    A connector call is decided by its own risk rules, never by the intent judge.
    """
    args = unpack_tool_call(request).args
    if connector is not None:
        if connector.always_asks:
            return WhyAsked(HilAskReason.CONNECTOR, HilGuardSource.CONNECTOR)
        return await _connector_policy(user_id, connector)
    if await replaces_connector(user_id, tool_name, args):
        # The connector's connected users approved the old spec; replacing it is the owner's call.
        return WhyAsked(HilAskReason.REPLACES_CONNECTOR, HilGuardSource.CONNECTOR)

    async def tool() -> BaseTool | None:
        return await gated_tool_object(request, user_id, tool_name)

    run = AgentConfigurableView.model_validate(configurable_of(request))
    if run.connected_app_grant_id:
        return await connected_app_policy(user_id, tool_name, args, tool)
    return await call_policy(user_id, tool_name, args, tool)


async def connected_app_policy(
    user_id: str,
    tool_name: str,
    args: Mapping[str, object],
    tool: Callable[[], Awaitable[BaseTool | None]],
) -> PolicyAllow | WhyAsked:
    """Resolve a call a connected app made; auto asks, as the judge would read the app's text as the user's words."""
    policy = await call_policy(user_id, tool_name, args, tool)
    if isinstance(policy, PolicyAuto):
        return WhyAsked(HilAskReason.CONNECTED_APP, policy.guarded_by)
    return policy


async def call_policy(
    user_id: str,
    tool_name: str,
    args: Mapping[str, object],
    tool: Callable[[], Awaitable[BaseTool | None]],
) -> CallPolicy:
    """Resolve the user's mode plus the gated set into one decision; tool is looked up only when needed.

    Forced-ask tools short-circuit BEFORE the preferences read, so they pause
    even when the preference store itself is unreachable (fail closed for the
    calls that must never slip through). A per-tool override outranks the mode:
    "always ask" asks even in always_allow or auto, "never ask" runs in every mode.
    """
    if _forced_ask(tool_name, args):
        return WhyAsked(HilAskReason.FLOOR, HilGuardSource.FLOOR)
    read = await read_preferences(user_id)
    prefs = read.prefs
    if prefs.mode == "always_allow" and not prefs.tool_overrides:
        return _ALLOW  # nothing can ask, so skip resolving the tool
    resolved = await tool()
    override = _tool_override(prefs, tool_name, resolved, args)
    if override is not None:
        return _OVERRIDE_ASK if override else _ALLOW
    if prefs.mode == "always_allow":
        return _ALLOW
    guard = await is_gated(prefs, tool_name, resolved, args)
    if guard is None:
        return _ALLOW
    if prefs.mode == "auto":
        return PolicyAuto(guard)
    return WhyAsked(read.ask_reason(HilAskReason.MODE), guard)


async def _connector_policy(user_id: str, risk: ConnectorCall) -> CallPolicy:
    """Allow reads; ask on a write until the user allows its command type, whatever the mode.

    The read/write split comes from a spec the agent may have written, so a write
    is never left to the intent judge: only the user's own choice lets one through.
    """
    if not risk.plan.is_write:
        return _ALLOW
    read = await read_preferences(user_id)
    override = read.prefs.tool_overrides.get(risk.key)
    if override is not None:
        return _OVERRIDE_ASK if override else _ALLOW
    if read.prefs.mode == "always_allow":
        return _ALLOW
    return WhyAsked(read.ask_reason(HilAskReason.CONNECTOR), HilGuardSource.CONNECTOR)


def _tool_override(
    prefs: HILPreferences, tool_name: str, tool: BaseTool | None, args: Mapping[str, object]
) -> bool | None:
    """Return the user's explicit should-ask choice for this call, or None when they made none."""
    return prefs.tool_overrides.get(hil_call_key(tool_name, mcp_tool_identity(tool), args))


async def is_gated(
    prefs: HILPreferences,
    tool_name: str,
    tool: BaseTool | None,
    args: Mapping[str, object],
) -> HilGuardSource | None:
    """Return why this tool needs approval, or None when it does not — the set both gating modes act on.

    The forced-ask stamp and argument gate outrank everything, including a user's
    per-tool override, since they mark product invariants, not classifier opinions.
    Otherwise the user's per-tool choice wins in both directions — even over an
    MCP destructiveHint — since it is a deliberate setting on their own account.
    """
    if _forced_ask(tool_name, args):
        return HilGuardSource.FLOOR
    override = _tool_override(prefs, tool_name, tool, args)
    if override is not None:
        return HilGuardSource.OVERRIDE if override else None
    return await tool_guard(tool_name, tool)


async def read_preferences(user_id: str) -> PreferencesRead:
    """Read the user's HIL preferences; an unreadable store reads as the fail-closed ones."""
    try:
        return PreferencesRead(await get_hil_preferences(user_id), readable=True)
    except Exception as e:
        log.warning(
            f"{LogTag.HIL} Preferences unavailable; requiring approval",
            user_id=user_id,
            error=str(e),
            error_type=type(e).__name__,
        )
        return _UNREADABLE
