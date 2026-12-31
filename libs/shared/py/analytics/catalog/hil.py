"""Human-in-the-loop approval events."""

from typing import ClassVar, Literal, TypedDict

from shared.py.analytics.catalog.base import ServerEvent
from shared.py.analytics.catalog.properties import Identifier
from shared.py.approvals import (
    DecidedOutcome,
    HilAskReason,
    HilGuardSource,
    HilRunReason,
    JevChoice,
    UndecidedOutcome,
)

__all__ = [
    "ApprovalDecided",
    "HilCardShown",
    "HilDecisionSubmitted",
    "HilJudgeProperties",
    "HilResumed",
    "HilRevoked",
]


class ApprovalDecided(ServerEvent):
    """A user decided one pending approval (outcome) or a batch of them (batch, decisions, resolved)."""

    event: ClassVar[str] = "approval:decided"
    budget_per_user_day: ClassVar[int] = 10

    outcome: DecidedOutcome | None = None
    batch: bool | None = None
    decisions: int | None = None
    resolved: int | None = None


class HilJudgeProperties(TypedDict, total=False):
    """What auto mode's judge answered about a call, as _HilJudgedEvent's properties; empty when it did not run."""

    judge_choice: JevChoice
    judge_confidence: float
    judge_objection: float | None


class _HilJudgedEvent(ServerEvent):
    """A HIL event about one gated call; the judge_* properties are set only when auto mode's judge answered."""

    judge_choice: JevChoice | None = None
    judge_confidence: float | None = None
    judge_objection: float | None = None


class HilCardShown(_HilJudgedEvent):
    """A ledger approval card was registered, held for the run's drain or streamed."""

    event: ClassVar[str] = "hil:card_shown"
    budget_per_user_day: ClassVar[int] = 10

    approval_id: Identifier
    tool_name: Identifier
    ledger_version: int
    background: bool
    asked_because: HilAskReason
    guarded_by: HilGuardSource
    # The integration id the call acts in; absent when the gate could not resolve one.
    integration: Identifier | None = None


#: Where an approval decision was made: a card tap, the batch review, a chat reply, or auto mode's judge.
HilDecisionVia = Literal["card", "batch", "chat", "auto"]
# Where the standing permission that ran an auto decision reaches: one task, or every run.
HilStandingScope = Literal["task", "app"]


class HilDecisionSubmitted(_HilJudgedEvent):
    """A gated call was decided: a committed ledger decision, or auto mode's judge settling it with no card."""

    event: ClassVar[str] = "hil:decision_submitted"
    budget_per_user_day: ClassVar[int] = 10

    # Named decision, not outcome: the live "HIL decisions submitted, by decision" insight breaks down on it.
    decision: DecidedOutcome
    tool_name: Identifier
    via: HilDecisionVia
    # Set only when a standing permission the user granted let auto mode run the call.
    standing_scope: HilStandingScope | None = None
    # Absent on an auto decision, which settles the call before any ledger row exists.
    approval_id: Identifier | None = None
    ledger_version: int | None = None
    card_age_seconds: float | None = None
    # Set only on an auto decision: why the judge ran it, and why the tool is gated at all.
    ran_because: HilRunReason | None = None
    guarded_by: HilGuardSource | None = None
    integration: Identifier | None = None


class HilRevoked(ServerEvent):
    """A pending ledger approval was closed undecided: withdrawn, cancelled by a Stop, or expired."""

    event: ClassVar[str] = "hil:revoked"
    budget_per_user_day: ClassVar[int] = 50

    approval_id: Identifier
    ledger_version: int
    revoker: Identifier
    outcome: UndecidedOutcome


class HilResumed(ServerEvent):
    """A parked todo or workflow run was re-queued after its approval was granted."""

    event: ClassVar[str] = "hil:resumed"
    budget_per_user_day: ClassVar[int] = 50

    approval_id: Identifier
    owner_run_type: Literal["todo", "workflow"]
