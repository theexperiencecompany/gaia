"""Approval domain types: how an approval ended, who decided it, what it did, and why it asked.

The persisted conversation log and the analytics catalog both read these; the catalog imports them from here.
"""

from enum import StrEnum
from typing import Literal


class ApprovalOutcome(StrEnum):
    """How an approval ended; an approval with no outcome is still pending."""

    APPROVED = "approved"
    DENIED = "denied"
    # Nobody answered before it ran out of time.
    EXPIRED = "expired"
    # The user stopped the work or moved on before deciding.
    CANCELLED = "cancelled"
    # GAIA closed the request itself: the agent withdrew it, or the run it held is gone.
    WITHDRAWN = "withdrawn"


class ApprovalDecider(StrEnum):
    """Who approved or denied: the user, or auto mode's intent judge."""

    USER = "user"
    AUTO = "auto"


class ActionResult(StrEnum):
    """What happened to an approved action; none until it starts."""

    EXECUTING = "executing"
    EXECUTED = "executed"
    FAILED = "failed"
    # The run died mid-call, so whether the action landed cannot be known; never retried.
    UNKNOWN = "unknown"


#: The outcomes a user or auto mode decides; the rest the system assigns.
DecidedOutcome = Literal[ApprovalOutcome.APPROVED, ApprovalOutcome.DENIED]
DECIDED_OUTCOMES: frozenset[ApprovalOutcome] = frozenset(
    {ApprovalOutcome.APPROVED, ApprovalOutcome.DENIED}
)
#: How an approval ends when nobody decided it.
UndecidedOutcome = Literal[
    ApprovalOutcome.EXPIRED, ApprovalOutcome.CANCELLED, ApprovalOutcome.WITHDRAWN
]


class ApprovalStatus(StrEnum):
    """Where an approval stands, as the conversation log has it: the one status every surface renders."""

    WAITING = "waiting"
    APPROVED = "approved"
    # Approved with a change the user asked for: the stored call never runs as it stands.
    APPROVED_WITH_CHANGE = "approved_with_change"
    DENIED = "denied"
    EXPIRED = "expired"
    CANCELLED = "cancelled"
    WITHDRAWN = "withdrawn"


class JevChoice(StrEnum):
    """The choice labels the JEV questions offer (prompts.py criteria) and answers carry."""

    AUTHORIZED = "authorized"
    FORBIDDEN = "forbidden"
    UNCLEAR = "unclear"
    # The objection question's other answer: nothing objects.
    PERMITTED = "permitted"


class HilAskReason(StrEnum):
    """The one reason a gated call asked the user instead of running."""

    # The product always asks: ALWAYS_ASK_TOOLS, or an argument ARGUMENT_GATED_TOOLS names.
    FLOOR = "floor"
    # The user set this tool to always ask.
    OVERRIDE = "override"
    # The user's mode asks before every gated call.
    MODE = "mode"
    PREFERENCES_UNREADABLE = "preferences_unreadable"
    # Auto mode never judges a call an outside app's conversation started.
    CONNECTED_APP = "connected_app"
    # A connector call that always asks, or a write the user has not allowed.
    CONNECTOR = "connector"
    REPLACES_CONNECTOR = "replaces_connector"
    NEVER_AUTO = "never_auto"
    NO_REQUEST = "no_request"
    JUDGE_OBJECTION = "judge_objection"
    JUDGE_CREDENTIAL = "judge_credential"
    JUDGE_NOT_CONFIDENT = "judge_not_confident"
    JUDGE_NO_MATCH = "judge_no_match"
    RECENTLY_DENIED = "recently_denied"
    TARGET_UNTRACED = "target_untraced"
    JUDGE_FAILED = "judge_failed"
    TOOL_UNRESOLVED = "tool_unresolved"
    INSTRUCTIONS_UNREADABLE = "instructions_unreadable"
    # The email a send would deliver could not be read to check who it reaches.
    MAIL_UNREADABLE = "mail_unreadable"


class HilRunReason(StrEnum):
    """Why auto mode ran a gated call without asking."""

    AUTHORIZED = "authorized"
    CONTAINED = "contained"
    GO_AHEAD = "go_ahead"
    STANDING = "standing"
    ONLY_TELLS_THEM = "only_tells_them"


class HilGuardSource(StrEnum):
    """Why a tool is gated at all: which rule or verdict put it behind approval."""

    FLOOR = "floor"
    OVERRIDE = "override"
    # The integration's curated destructive_tools.
    REVIEWED_LIST = "reviewed_list"
    # The MCP server's own destructiveHint.
    MCP_HINT = "mcp_hint"
    # An internal tool's own flag in the registry.
    REGISTRY = "registry"
    # A model verdict stored by an earlier call.
    CLASSIFIED = "classified"
    # A model verdict made for this call.
    CLASSIFIED_NOW = "classified_now"
    # Classification failed, so the tool is gated (fail closed).
    CLASSIFY_FAILED = "classify_failed"
    CONNECTOR = "connector"
