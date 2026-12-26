"""What a workflow run's prompt reads off the trigger that fired it."""

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.constants.agents import PLAYBOOK_FALLBACK_CONTEXT_KEY
from app.constants.hil import APPROVAL_TICKET_CONTEXT_KEY
from app.constants.waits import WAIT_MET_CONTEXT_KEY
from app.constants.workflows import WorkflowDelivery
from app.models.legacy_delivery import LEGACY_RUN_NOTIFY_KEY, delivery_from_legacy_flag
from app.models.trigger_gate_models import QuietHoursStamp
from app.models.typed_answer import TypedAnswer


class TriggerEmailData(BaseModel):
    """The ``email_data`` of a Gmail-triggered run, as the prompt reads it."""

    model_config = ConfigDict(extra="ignore")

    sender: str = "Unknown"
    subject: str = "No Subject"
    message_text: str = ""


class WorkflowTriggerContext(BaseModel):
    """The keys ``format_workflow_execution_message`` reads off a run's trigger context.

    The bag itself is open by construction — schedulers spread arbitrary provider
    trigger data through it alongside the agent's own keys — so this is a view of
    it, parsed once here, not its full shape.
    """

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    tracked_todos_context: str = ""
    workflow_id: str | None = None
    workflow_delivery: WorkflowDelivery = WorkflowDelivery.NOW
    playbook_fallback: str | None = Field(
        default=None, validation_alias=PLAYBOOK_FALLBACK_CONTEXT_KEY
    )
    type: str | None = None
    email_data: TriggerEmailData = Field(default_factory=TriggerEmailData)
    triggered_at: str = "Unknown"
    # Provider payload of a trigger-fired run: open shape, read via _event_accounts.
    trigger_data: dict[str, object] = Field(default_factory=dict)
    quiet_hours: QuietHoursStamp | None = None
    wait_met: str | None = Field(default=None, validation_alias=WAIT_MET_CONTEXT_KEY)
    # One name, no alias: only the queue writes ANSWERED_CONTEXT_KEY, and strips it from a caller's bag.
    answered_in_their_words: TypedAnswer | None = None
    # A run resumed after the user approved its step: the step to redeem instead of asking again.
    approval_ticket: str | None = Field(default=None, validation_alias=APPROVAL_TICKET_CONTEXT_KEY)

    @model_validator(mode="before")
    @classmethod
    def _legacy_notify_flag_is_a_delivery(cls, data: object) -> object:
        """Map the old notify flag a context queued or logged before delivery modes carries."""
        return delivery_from_legacy_flag(
            data, flag_key=LEGACY_RUN_NOTIFY_KEY, delivery_key="workflow_delivery"
        )
