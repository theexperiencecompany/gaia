"""Request/response schemas for HIL approval + preference endpoints."""

from enum import StrEnum
from typing import Self

from pydantic import BaseModel, Field, model_validator

from app.constants.hil import ApprovalDecision
from app.models.hil_models import ApprovalScope, HILMode, HILPreferences
from app.models.workflow_models import DraftedWorkflow
from app.schemas.common import ResponseModel
from shared.py.approvals import ActionResult, ApprovalOutcome


class ApprovalDecisionRequest(BaseModel):
    """Body for a button approval decision (approve/deny, with scope and feedback)."""

    decision: ApprovalDecision
    feedback: str | None = Field(default=None, max_length=2000)
    scope: ApprovalScope = "once"
    # The call as the user edited it before approving: a drafted workflow, the one tool that takes edits.
    args: DraftedWorkflow | None = None

    @model_validator(mode="after")
    def edits_only_an_approval(self) -> Self:
        """Refuse changed args on anything but a one-time approval: a denial runs nothing to change."""
        if self.args is not None and (self.decision != "approve" or self.scope != "once"):
            raise ValueError("args ride only a one-time approve")
        return self


class DecisionRefusal(StrEnum):
    """Why a decision did not commit."""

    # The log already holds a decision (another tap, an expiry, a stop): outcome says which.
    ALREADY_DECIDED = "already_decided"
    NOT_FOUND = "not_found"
    FORBIDDEN = "forbidden"
    ERROR = "error"


class ApprovalDecisionResponse(BaseModel):
    """Result of relaying an approval decision to the awaiting gate."""

    success: bool
    # Why success is False, with how the approval stands; a committed tap carries the outcome it committed.
    reason: DecisionRefusal | None = None
    outcome: ApprovalOutcome | None = None
    action: ActionResult | None = None


class BatchDecisionItem(BaseModel):
    """One approval's decision within a batch."""

    approval_id: str
    decision: ApprovalDecision
    feedback: str | None = Field(default=None, max_length=2000)


class BatchApprovalDecisionRequest(BaseModel):
    """Body for deciding several pending approvals in one submission."""

    decisions: list[BatchDecisionItem] = Field(min_length=1, max_length=25)


class BatchDecisionOutcome(BaseModel):
    """Per-approval outcome of a batch decision."""

    approval_id: str
    resolved: bool
    # Set when resolved is False.
    reason: DecisionRefusal | None = None
    # How the approval stands when the item did not commit.
    outcome: ApprovalOutcome | None = None
    action: ActionResult | None = None


class BatchApprovalDecisionResponse(BaseModel):
    """Result of a batch decision: each approval's individual outcome."""

    outcomes: list[BatchDecisionOutcome]


class HILPreferencesResponse(ResponseModel, HILPreferences):
    """A user's HIL preferences as returned by the preferences endpoints."""


class UpdateHILPreferencesRequest(BaseModel):
    """Partial update to a user's HIL preferences; omitted fields are left unchanged."""

    mode: HILMode | None = None
    tool_overrides: dict[str, bool] | None = None
    never_auto_tools: list[str] | None = None


class SetToolOverrideRequest(BaseModel):
    """Body for setting or clearing one tool's approval override."""

    # True = always ask, False = never ask, None = clear override (use default).
    ask: bool | None = None
