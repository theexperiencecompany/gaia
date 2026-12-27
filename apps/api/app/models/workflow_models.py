"""
Clean and lean workflow models for GAIA workflow system.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum, StrEnum
from typing import Annotated, Any, Self, TypedDict, override
import uuid

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    field_serializer,
    field_validator,
    model_validator,
)

from app.constants.notifications import NotificationChannel
from app.constants.workflows import WorkflowDelivery
from app.models.document_models import StoredDocument
from app.models.field_types import Int32, NonBlankStr
from app.models.scheduler_models import (
    BaseScheduledTask,
    DeactivationReason,
    ScheduledTaskStatus,
)
from app.models.trigger_configs import TriggerConfigData, TriggerName
from app.models.trigger_gate_models import GateCondition, GateEdit, TriggerGate, TriggerGateView
from app.schemas.common import ResponseModel
from app.utils.cron_utils import get_next_run_time
from app.utils.errors import OwnerNotFoundError
from app.utils.schedule import validate_recurring_schedule
from app.utils.timezone import Timezone, ValidTimezone
from shared.py.wide_events import log

HEX_COLOR_PATTERN = r"^#[0-9a-fA-F]{6}$"


class TriggerType(str, Enum):
    """What caused a run.

    - MANUAL: Triggered by user action
    - SCHEDULE: Triggered by cron schedule
    - INTEGRATION: Triggered by external service (calendar, email, github, etc.)
    - SCHEDULED_TODO: A tracked todo firing on its own schedule
    - TODO_TRIGGER: A tracked todo woken by an integration event it subscribed to

    The last two were bare strings written at one site and read at another, which
    is exactly the drift an enum exists to stop.
    """

    MANUAL = "manual"
    SCHEDULE = "schedule"
    INTEGRATION = "integration"
    SCHEDULED_TODO = "scheduled_todo"
    TODO_TRIGGER = "todo_trigger"


def new_workflow_id() -> str:
    """Mint a workflow id: by the model's default, or by a creator that needs it before the insert."""
    return f"wf_{uuid.uuid4().hex[:12]}"


def refuse_email_channel(channel: NotificationChannel) -> NotificationChannel:
    """Return the channel unless it is email: the email adapter renders no workflow result."""
    if channel is NotificationChannel.EMAIL:
        raise ValueError("a workflow's result cannot be sent by email; pick a chat app")
    return channel


#: A channel a workflow's result can be sent on.
ResultChannel = Annotated[NotificationChannel, AfterValidator(refuse_email_channel)]


def require_deliverable_channel(
    delivery: WorkflowDelivery, channel: NotificationChannel | None
) -> None:
    """Refuse a delivery channel a result cannot reach: one on a mode that pushes nothing, or email.

    Only a 'now' result is sent somewhere, and the email adapter renders no workflow result.
    """
    if channel is None:
        return
    if delivery is not WorkflowDelivery.NOW:
        raise ValueError(f"a delivery channel needs delivery 'now', not '{delivery.value}'")
    refuse_email_channel(channel)


class WorkflowOrigin(StrEnum):
    """What created a workflow; WorkflowCreated's origin plus the provisioner's system."""

    USER_CREATED = "user_created"
    CHAT_AGENT = "chat_agent"
    TODO_CONVERTED = "todo_converted"
    TODO_REQUESTED = "todo_requested"
    SYSTEM = "system"


class IntegrationRef(BaseModel):
    """Lightweight integration reference for workflow responses."""

    id: str
    name: str


class WorkflowStep(ResponseModel):
    """A single step in a workflow."""

    id: str = Field(
        default_factory=lambda: str(uuid.uuid4()),
        min_length=1,
        description="Identifies the step within its workflow",
    )
    title: str = Field(description="Clear, actionable title for the step")
    category: str = Field(
        default="general",
        description="Category for routing (e.g., gmail, notion, todos, reminders)",
    )
    description: str = Field(description="Detailed description of what this step accomplishes")


# LLM Output Models for Workflow Generation
class GeneratedStep(BaseModel):
    """Minimal schema for LLM-generated workflow steps."""

    title: str = Field(description="Human-readable step name")
    category: str = Field(description="Category for routing")
    description: str = Field(description="What this step accomplishes")


class GeneratedWorkflow(BaseModel):
    """Schema for LLM workflow generation output."""

    steps: list[GeneratedStep] = Field(min_length=1, description="List of workflow steps")


class TriggerConfig(BaseModel):
    """Configuration for workflow triggers.

    Uses a discriminated union pattern for type-safe provider configs.
    Provider-specific data is stored in `trigger_data` field.
    """

    # Clients post draft-only keys (trigger_slug, integration_id, flat trigger fields) beside the
    # config: accepted, as the schema says, and dropped, since every stored member is a column.
    model_config = ConfigDict(extra="ignore", json_schema_extra={"additionalProperties": True})

    type: TriggerType = Field(description="Type of trigger")

    # Specific trigger slug (e.g., "calendar_event_created", "github_commit_event")
    # Used by frontend to identify which trigger is selected
    trigger_name: TriggerName | None = Field(
        default=None,
        description="Specific trigger slug for identification",
    )

    # Type-safe provider config using discriminated union
    trigger_data: TriggerConfigData | None = Field(
        default=None,
        description="Provider-specific trigger configuration",
    )

    # Composio trigger tracking
    composio_trigger_ids: list[str] | None = Field(
        default=None,
        description="List of Composio trigger IDs registered for this workflow",
    )

    # Schedule configuration (generic, not provider-specific)
    cron_expression: str | None = Field(
        default=None, description="Cron expression for scheduled workflows"
    )
    # None (not "UTC") is the unset sentinel so callers can distinguish a
    # timezone the user explicitly chose in the UI from one they never set —
    # the former is authoritative, the latter falls back to the resolved user tz.
    timezone: ValidTimezone | None = Field(
        default=None, description="Timezone for scheduled execution"
    )
    next_run: datetime | None = Field(default=None, description="Next scheduled execution time")

    def calculate_next_run(
        self, base_time: datetime | None = None, user_timezone: str | None = None
    ) -> datetime | None:
        """Calculate the next run time from the cron expression. Returns UTC.

        The schedule runs in ``user_timezone`` if given, else the trigger's own
        stored timezone, else UTC. Both accept IANA names or "+05:30" offsets.
        ``get_next_run_time`` interprets the cron in that zone and returns UTC.
        """
        if self.type != TriggerType.SCHEDULE or not self.cron_expression:
            return None

        schedule_tz = Timezone.parse_strict(user_timezone or self.timezone)
        try:
            return get_next_run_time(self.cron_expression, base_time, schedule_tz)
        except Exception as e:
            log.error("Error calculating next run time", error=str(e), error_type=type(e).__name__)
            return None

    def update_next_run(
        self, base_time: datetime | None = None, user_timezone: str | None = None
    ) -> bool:
        """Update the next_run field; return True if it changed."""
        old_next_run = self.next_run
        self.next_run = self.calculate_next_run(base_time, user_timezone)
        return old_next_run != self.next_run


def _require_valid_schedule(trigger_config: TriggerConfig) -> TriggerConfig:
    """Apply the recurring-schedule rule to a trigger config a caller is writing."""
    if trigger_config.cron_expression is not None:
        validate_recurring_schedule(trigger_config.cron_expression)
    return trigger_config


#: A trigger config on its way in. Stored configs stay plain TriggerConfig so a
#: legacy schedule that breaks the rule still loads and can be fixed.
NewTriggerConfig = Annotated[TriggerConfig, AfterValidator(_require_valid_schedule)]


def _strip_server_managed_trigger_fields(config: TriggerConfig) -> TriggerConfig:
    """Drop fields only the server may set from a client-supplied trigger config."""
    return config.model_copy(update={"composio_trigger_ids": None, "next_run": None})


def public_trigger_config(config: TriggerConfig) -> TriggerConfig:
    """The trigger config anonymous readers may see: no registered trigger ids or computed next run."""
    return TriggerConfig(
        type=config.type,
        trigger_name=config.trigger_name,
        trigger_data=config.trigger_data,
        cron_expression=config.cron_expression,
        timezone=config.timezone,
    )


class WorkflowCreator(TypedDict):
    """The public-facing creator card built by ``format_creator``.

    A ``TypedDict``, not a model: it rides inside the untyped card dicts of
    ``PublicWorkflowsResponse.workflows`` as well as ``Workflow.creator``, so it
    has to stay a plain dict on the wire for both.
    """

    id: str | None
    name: str
    avatar: str | None


class Workflow(BaseScheduledTask, ResponseModel):
    """Main workflow model extending BaseScheduledTask for scheduling capabilities."""

    # Override ID generation for workflows - always generate ID
    id: str = Field(  # ty: ignore[incompatible-mutable-override]  # a workflow always has an id; the scheduler never clears one
        default_factory=new_workflow_id,
        description="Unique identifier",
    )

    user_id: str | None = Field(  # ty: ignore[incompatible-attribute-override]  # a template has no owner and is never scheduled
        ..., description="The user who owns this workflow; None for a GAIA template"
    )

    @property
    def owner_id(self) -> str:
        """The owner's id, for work only an owned workflow does; a GAIA template never runs."""
        if self.user_id is None:
            raise OwnerNotFoundError(None)
        return self.user_id

    title: str = Field(min_length=1, description="Title of the workflow")
    description: str = Field(
        default="",
        description="Short display description for cards/UI (1-2 sentences)",
    )
    prompt: str = Field(
        default="",
        description="Detailed execution instructions for AI. Falls back to description if not set.",
    )
    icon: str | None = Field(
        default=None,
        max_length=64,
        description="User-chosen icon slug (gaia-icons component name) shown when the workflow has no integration icons.",
    )
    icon_color: str | None = Field(
        default=None,
        pattern=HEX_COLOR_PATTERN,
        description="Hex color for the user-chosen icon.",
    )
    steps: list[WorkflowStep] = Field(
        description="List of workflow steps to execute", max_length=10
    )

    # Configuration
    trigger_config: TriggerConfig = Field(description="Trigger configuration")
    # A sibling of trigger_config, so a client that rebuilds the trigger cannot drop it.
    gate: TriggerGate | None = Field(
        default=None,
        description="The check a fired integration event must pass before this workflow runs",
    )

    # Workflow-specific fields
    activated: bool = Field(
        default=True,
        description="Whether the workflow is activated and can be executed",
    )
    deactivated_reason: DeactivationReason | None = Field(
        default=None,
        description=(
            "Why the workflow is not activated. None means the user turned it off "
            "themselves — only system-paused workflows may be resumed automatically."
        ),
    )
    delivery: WorkflowDelivery = Field(
        description=(
            "How a finished run's result reaches the user: pushed now, held for the "
            "next brief, or kept silent in the workflow's conversation. Failures "
            "always notify."
        ),
    )
    delivery_channel: NotificationChannel | None = Field(
        default=None,
        description=(
            "Where a 'now' result is sent when the user named a place for it (WhatsApp, "
            "Telegram, ...); None sends it where the user is reached. The one owner of "
            "where results go: a workflow's prompt never names a channel."
        ),
    )
    last_executed_at: datetime | None = Field(default=None)

    @field_serializer("last_executed_at", when_used="json")
    def serialize_last_executed_at(self, value: datetime | None) -> str | None:
        """Serialize the last-executed timestamp to an ISO string (or None)."""
        return value.isoformat() if value is not None else None

    # Community features
    is_public: bool = Field(
        default=False,
        description="Whether this workflow is published to the community marketplace",
    )
    is_explore: bool = Field(
        default=False,
        description="Whether this is a curated explore card (seeded, listed ahead of community)",
    )
    slug: str | None = Field(
        default=None,
        description="Human-readable URL slug derived from title. Unique among public workflows.",
    )
    created_by: str | None = Field(
        default=None,
        description="User ID of the original creator (for public workflows)",
    )

    # Execution tracking
    error_message: str | None = Field(default=None, description="Error message if workflow failed")

    # Statistics
    total_executions: int = Field(default=0, description="Total number of executions")
    successful_executions: int = Field(default=0, description="Number of successful executions")

    # Set on workflows generated for a todo
    is_todo_workflow: bool = Field(
        default=False,
        description="Whether this workflow was auto-generated for a todo item",
    )
    source_todo_id: str | None = Field(
        default=None,
        description="ID of the source todo if is_todo_workflow=True",
    )
    # System workflow fields (for auto-provisioned workflows created on integration connect)
    source_integration: str | None = Field(
        default=None,
        description="Which integration provisioned this workflow. e.g. 'gmail', 'googlecalendar'.",
    )
    system_workflow_key: str | None = Field(
        default=None,
        description=(
            "Stable identifier linking this document back to its definition in code. "
            "Used for reset-to-default and idempotency. e.g. 'gmail:email_intelligence'."
        ),
    )

    @computed_field(description="Auto-provisioned by GAIA when an integration is connected.")
    @property
    def is_system_workflow(self) -> bool:
        """Whether GAIA provisioned this workflow: exactly when it links to a definition in code."""
        return self.system_workflow_key is not None

    integration_ids: list[str] = Field(
        default_factory=list,
        description=(
            "Integration ids this workflow uses — picked by the user or identified "
            "from intent by the workflow assistant. Scopes the tool palette when "
            "generating steps. Connection state is never stored here: "
            "required/missing integrations are derived from the steps at read time."
        ),
    )

    @model_validator(mode="after")
    def gate_only_on_an_integration_trigger(self) -> "Workflow":
        """Refuse a gate on a trigger that carries no event for it to read."""
        if self.gate is not None and self.trigger_config.type is not TriggerType.INTEGRATION:
            raise ValueError("a gate needs an integration trigger")
        require_deliverable_channel(self.delivery, self.delivery_channel)
        return self

    @property
    @override
    def recurrence(self) -> str | None:
        """The trigger's cron: a schedule workflow's one schedule, absent for any other trigger."""
        trigger = self.trigger_config
        return trigger.cron_expression if trigger.type is TriggerType.SCHEDULE else None

    @property
    @override
    def due_at(self) -> datetime | None:
        """The trigger's next run, so a workflow with none never matches the due scan."""
        return self.trigger_config.next_run


# Request/Response models for API


class WorkflowWithIntegrations(Workflow):
    """Read-time view of a workflow: the persisted `Workflow` plus its computed
    integration requirements. Never persisted — the storage model is `Workflow`;
    these fields are populated by the service on read paths only."""

    required_integrations: list[IntegrationRef] | None = Field(
        default=None,
        description="Integration IDs required by the workflow's steps.",
    )
    missing_integrations: list[IntegrationRef] | None = Field(
        default=None,
        description="Required integrations the user has not connected yet.",
    )
    gate: TriggerGateView | None = Field(  # ty: ignore[incompatible-mutable-override]  # the API's view of the gate, set once when the response is built
        default=None,
        description="The check a fired integration event must pass before this workflow runs",
    )
    creator: WorkflowCreator | None = Field(
        default=None,
        description="Creator info hydrated for public workflow lookups.",
    )


class DraftedWorkflow(BaseModel):
    """A workflow as the user reviews it before it is created: what an approval of a draft may carry."""

    title: str = Field(min_length=1, description="Title of the workflow")
    description: str | None = Field(
        default=None,
        description="Short optional display description (1-2 sentences)",
    )
    prompt: str = Field(min_length=1, description="Detailed execution instructions for the AI")
    icon: str | None = Field(
        default=None, max_length=64, description="User-chosen icon slug (gaia-icons component name)"
    )
    icon_color: str | None = Field(
        default=None,
        pattern=HEX_COLOR_PATTERN,
        description="Hex color for the user-chosen icon",
    )
    trigger_config: NewTriggerConfig = Field(description="Trigger configuration")
    runs_only_when: GateCondition | None = Field(
        default=None,
        description="GAIA's drafted condition for an integration trigger, stored as GAIA's gate",
    )
    delivery: WorkflowDelivery = Field(
        description=(
            "How a finished run's result reaches the user. Required: every creator "
            "(the user, the agent from the user's intent, a system definition) "
            "decides it explicitly."
        ),
    )
    delivery_channel: NotificationChannel | None = Field(
        default=None,
        description=(
            "Where a 'now' result is sent when the user named a place for it (WhatsApp, "
            "Telegram, ...); None sends it where the user is reached. The one owner of "
            "where results go: a workflow's prompt never names a channel."
        ),
    )
    integration_ids: list[str] | None = Field(
        default=None,
        description=(
            "Integration ids this workflow uses, picked by the user or identified "
            "from intent. Scopes the tool palette when generating steps."
        ),
    )

    @field_validator("title", "prompt")
    @classmethod
    def validate_non_empty_strings(cls, v: str) -> str:
        """Require non-blank title/prompt and strip surrounding whitespace."""
        if not v or not v.strip():
            raise ValueError("Field cannot be empty or contain only whitespace")
        return v.strip()

    @field_validator("description")
    @classmethod
    def validate_optional_description(cls, v: str | None) -> str | None:
        """Normalize an optional description, coercing blank values to None/empty."""
        if v is not None and not v.strip():
            return ""
        return v.strip() if v else None

    @field_validator("trigger_config")
    @classmethod
    def strip_server_managed_trigger_fields(cls, v: TriggerConfig) -> TriggerConfig:
        """Composio trigger ids and the computed next run are only ever set by the server."""
        return _strip_server_managed_trigger_fields(v)

    @model_validator(mode="after")
    def runs_only_when_needs_an_event(self) -> Self:
        """Refuse a drafted condition on a trigger that carries no event for it to read."""
        if self.runs_only_when is not None and self.trigger_config.type is not (
            TriggerType.INTEGRATION
        ):
            raise ValueError("runs_only_when needs an integration trigger")
        require_deliverable_channel(self.delivery, self.delivery_channel)
        return self


class CreateWorkflowRequest(DraftedWorkflow):
    """Request model for creating a new workflow."""

    steps: list[WorkflowStep] | None = Field(
        default=None,
        description="Optional pre-existing steps (e.g., from explore/community workflows). If provided, step generation will be skipped.",
        max_length=10,
    )
    generate_immediately: bool = Field(
        default=False, description="Generate steps immediately vs background"
    )

    # System workflow fields — set by provisioner, not by regular API users
    source_integration: str | None = Field(
        default=None,
        description="Which integration provisioned this workflow.",
    )
    system_workflow_key: str | None = Field(
        default=None,
        description="Stable key linking to the original definition in code.",
    )


class CreateWorkflowFromTodoRequest(BaseModel):
    """Request model for the todo → workflow migration helper.

    ``todo_id``/``todo_title`` are optional at the schema level on purpose: the
    endpoint rejects a payload missing either with a 400, and declaring them
    required here would turn that into FastAPI's 422 — a change to the contract
    the web client already codes against, not a typing fix.
    """

    todo_id: str | None = None
    todo_title: str | None = None
    todo_description: str | None = None


class UpdateWorkflowRequest(BaseModel):
    """Request model for updating an existing workflow."""

    title: str | None = Field(default=None)
    description: str | None = Field(default=None)
    prompt: str | None = Field(default=None)
    icon: str | None = Field(default=None, max_length=64)
    icon_color: str | None = Field(default=None, pattern=HEX_COLOR_PATTERN)
    steps: list[WorkflowStep] | None = Field(default=None)
    trigger_config: NewTriggerConfig | None = Field(default=None)
    gate: GateEdit | None = Field(
        default=None,
        description="Absent keeps the gate, null removes it, a value replaces it",
    )
    activated: bool | None = Field(default=None)
    delivery: WorkflowDelivery | None = Field(default=None)
    delivery_channel: NotificationChannel | None = Field(
        default=None,
        description="Where a 'now' result is sent; explicit null sends it where the user is reached",
    )
    integration_ids: list[str] | None = Field(default=None)

    @field_validator("title", "prompt")
    @classmethod
    def validate_optional_non_empty_strings(cls, v: str | None) -> str | None:
        """Strip provided title/prompt updates and reject blank-only values."""
        if v is not None:
            if not v.strip():
                raise ValueError("Field cannot be empty or contain only whitespace")
            return v.strip()
        return v

    @field_validator("description")
    @classmethod
    def validate_optional_update_description(cls, v: str | None) -> str | None:
        """Normalize a description update, coercing blank values to None."""
        if v is None:
            return None
        stripped = v.strip()
        return stripped or None

    @field_validator("trigger_config")
    @classmethod
    def strip_server_managed_trigger_fields(cls, v: TriggerConfig | None) -> TriggerConfig | None:
        """Composio trigger ids and the computed next run are only ever set by the server."""
        if v is None:
            return None
        return _strip_server_managed_trigger_fields(v)


def as_read_view(workflow: Workflow) -> WorkflowWithIntegrations:
    """The wire shape of a workflow: a write path's plain ``Workflow`` widened
    to the read view (its computed integration fields empty)."""
    if isinstance(workflow, WorkflowWithIntegrations):
        return workflow
    return WorkflowWithIntegrations.model_validate(workflow.model_dump())


class WorkflowResponse(ResponseModel):
    """Response model for workflow operations."""

    workflow: WorkflowWithIntegrations
    message: str = Field(description="Success or status message")


class WorkflowListResponse(ResponseModel):
    """Response model for listing workflows."""

    workflows: list[WorkflowWithIntegrations]


class WorkflowExecutionRequest(BaseModel):
    """Request model for executing a workflow."""

    context: dict[str, Any] | None = Field(
        default=None, description="Additional context for execution"
    )


class WorkflowExecutionResponse(BaseModel):
    """Response model for workflow execution."""

    execution_id: str = Field(description="Unique ID for this execution")
    message: str


class WorkflowStatusResponse(BaseModel):
    """Response model for workflow status checks."""

    workflow_id: str
    activated: bool
    total_steps: int
    progress_percentage: float
    last_updated: datetime
    error_message: str | None = Field(default=None)


class RegenerateStepsRequest(BaseModel):
    """Request model for regenerating workflow steps."""

    reason: str | None = Field(default=None, description="Reason for regeneration")
    force_different_tools: bool = Field(
        default=False, description="Force the use of different tools"
    )
    integration_ids: list[str] | None = Field(
        default=None,
        description="Integration ids to scope regeneration; falls back to the workflow's own.",
    )


class PublicWorkflowStep(ResponseModel):
    """The step summary a marketplace card shows: what it does, not how."""

    id: str
    title: str
    description: str
    category: str


class PublicWorkflowCard(ResponseModel):
    """One marketplace card, as the community, explore and related lists emit it.

    The three lists share this shape; ``categories`` and ``total_executions``
    are set only where the list has them (explore, related) and are null on the
    others, so a consumer never has to guess which list a card came from.
    """

    id: str
    title: str
    description: str
    slug: str
    prompt: str
    icon: str | None = None
    icon_color: str | None = None
    # Present only on the built-in cards: lets the client dedupe against a
    # workflow the user was already provisioned, and name the integration that
    # sets it up automatically.
    system_workflow_key: str | None = None
    source_integration: str | None = None
    # The card advertises "Daily at 8am" / "on new email", so adding it has to
    # reproduce that trigger — without this the client can only guess, and every
    # added workflow silently became manual.
    trigger_config: TriggerConfig | None = None
    steps: list[PublicWorkflowStep]
    created_at: datetime
    creator: WorkflowCreator
    categories: list[str] | None = None
    total_executions: int | None = None


def public_workflow_steps(row: "PublicWorkflowRow") -> list[PublicWorkflowStep]:
    """The card's step summaries; an uncategorised step reads as ``general``."""
    return [
        PublicWorkflowStep(
            id=step.id,
            title=step.title,
            description=step.description,
            category=step.category or "general",
        )
        for step in row.steps
    ]


class PublicWorkflowsResponse(ResponseModel):
    """Response model for listing public workflows."""

    workflows: list[PublicWorkflowCard] = Field(
        description="List of public workflows with creator info"
    )
    total: int = Field(description="Total number of public workflows")


class ResetWorkflowResponse(BaseModel):
    """Response model for resetting a system workflow to its default definition."""

    success: bool = Field(description="Whether the workflow was reset")
    message: str = Field(description="Success or status message")


class WorkflowMessageResponse(BaseModel):
    """Acknowledgement for a workflow mutation that returns no entity."""

    message: str = Field(description="Human-readable outcome")


class PublishWorkflowResponse(BaseModel):
    """Response model for publishing a workflow."""

    message: str = Field(description="Success message")
    workflow_id: str = Field(description="ID of the published workflow")
    slug: str | None = Field(default=None, description="Public URL slug for the workflow")


class PromptTriggerHint(BaseModel):
    """The subset of a trigger config the magic-prompt generator reads.

    The workflow editor posts whatever it currently holds in the trigger form, so
    every field is optional and unknown keys are ignored — this is a hint for the
    LLM, never a trigger that gets persisted. ``type`` defaults to ``"manual"``
    but is nullable, matching the ``.get("type", "manual")`` this replaced: an
    omitted type means manual, an explicitly null one stays unset.
    """

    type: str | None = "manual"
    cron_expression: str | None = None
    trigger_name: str | None = None


class GenerateWorkflowPromptRequest(BaseModel):
    """Request model for AI-generated workflow instructions."""

    title: str | None = None
    description: str | None = None
    trigger_config: PromptTriggerHint | None = None
    existing_prompt: str | None = None  # non-empty → improve mode
    integration_ids: list[str] | None = Field(
        default=None,
        description="Integration ids the user picked, used to bias the suggestion.",
    )


class SuggestedTrigger(BaseModel):
    """AI-suggested trigger configuration returned alongside generated instructions."""

    type: str = Field(description="Trigger type: manual, schedule, or integration")
    cron_expression: str | None = Field(
        default=None, description="Cron expression for scheduled triggers"
    )
    trigger_name: str | None = Field(
        default=None,
        description="Specific integration trigger slug (e.g., gmail_new_message)",
    )


class GeneratedPromptOutput(BaseModel):
    """Structured LLM output for the magic-prompt generator.

    Used by PydanticOutputParser to extract both the prose instructions and
    a trigger suggestion from a single LLM response.
    """

    instructions: str = Field(
        description=(
            "200-400 words of imperative execution instructions written directly to "
            "the AI agent. Use second-person present tense ('Fetch...', 'Search...', "
            "'Send...'). Cover: goal, data gathering, processing, actions, and failure "
            "handling. No scheduling info, no markdown, no bullet points — flowing "
            "prose only."
        )
    )
    trigger_type: str = Field(
        description=(
            "Suggested trigger type based on the user's intent. Must be one of: "
            "'manual' (on-demand/one-off tasks), 'schedule' (recurring cadence), "
            "or 'integration' (external event like email, calendar, webhook)."
        )
    )
    cron_expression: str | None = Field(
        default=None,
        description=(
            "5-field cron expression when trigger_type is 'schedule'. Examples: "
            "daily 9 AM = '0 9 * * *', weekdays 8 AM = '0 8 * * 1-5', "
            "every Monday 10 AM = '0 10 * * 1', every hour = '0 * * * *'. "
            "Must be null when trigger_type is not 'schedule'."
        ),
    )
    trigger_name: str | None = Field(
        default=None,
        description=(
            "When trigger_type is 'integration', the specific trigger slug from the "
            "available integration triggers list. Must be null when trigger_type is "
            "not 'integration'."
        ),
    )
    delivery_channel: ResultChannel | None = Field(
        default=None,
        description=(
            "The chat app the user named as where results should go (send it to me on "
            "WhatsApp), or null when they named none. The instructions never mention it."
        ),
    )


class GenerateWorkflowPromptResponse(BaseModel):
    """Response model for AI-generated workflow instructions."""

    prompt: str
    suggested_trigger: SuggestedTrigger | None = None
    delivery_channel: NotificationChannel | None = None


class GeneratedPromptResult(TypedDict):
    """What ``generate_workflow_prompt`` hands back to its two callers.

    A ``TypedDict``, not the response model above (Type Safety item 6): the value
    never crosses a validation boundary — the endpoint builds the response model
    from it, and onboarding's ``_build_one_workflow`` reads the same two keys
    off the dict. Being a plain dict at runtime keeps both call sites working
    untouched while ty starts checking the keys.
    """

    prompt: str
    suggested_trigger: SuggestedTrigger | None
    delivery_channel: NotificationChannel | None


# Repository persistence models (Wave E migration)


class PlaybookDiscard(BaseModel):
    """The last playbook the worker dropped for this workflow, and why.

    A discard is otherwise silent data loss: the warning line ages out of log
    retention long before anyone asks why a workflow went back to running at
    full agent cost, and nothing on the workflow itself says it ever had a
    shortcut. ``wf_0d05167369cf`` lost a working playbook exactly that way.
    """

    playbook_id: str
    revision: int
    #: The worker's own reason string — ``stale_workflow_hash``,
    #: ``heal_attempts_exhausted``, ``suspect_streak_exhausted``.
    reason: str
    at: datetime
    #: Whatever the discarding call site named beside the reason (the heal
    #: attempt count, the suspect streak), rendered so one shape stores them all.
    details: dict[str, str] = Field(default_factory=dict)


class WorkflowDocument(Workflow, StoredDocument):
    """A stored workflow; extends Workflow so it doubles as the read model.

    Identity is the string business key id (wf_...). The service wraps it in
    WorkflowWithIntegrations only to attach computed integration fields.
    """

    # Resolves the Workflow.id vs StoredDocument.id diamond: a stored workflow always has its wf_ id.
    id: NonBlankStr = Field(default_factory=new_workflow_id)

    #: What a blocked run named as missing when it paused this workflow —
    #: not always what compute_required_integrations reads off the declared
    #: steps, so the resume side can't re-derive it. Empty otherwise.
    blocked_on_integrations: list[str] = Field(default_factory=list)
    #: Why the worker last dropped this workflow's playbook, so a workflow that
    #: quietly went back to full agent cost can say what happened to it.
    last_playbook_discard: PlaybookDiscard | None = None
    #: When it was last switched off, by the user or the system; None while activated.
    deactivated_at: datetime | None = None
    #: None on a workflow created before origins were recorded.
    created_via: WorkflowOrigin | None = None
    #: The chat GAIA last wrote its title and description in.
    source_conversation_id: str | None = None
    #: That chat's last log entry then; None while they are as the user or our code wrote them.
    worded_through_seq: Int32 | None = None
    #: GAIA has since reworded the title of a description that is the user's.
    titled_by_gaia: bool = False
    #: When an event last matched its integration trigger, to within the write throttle.
    trigger_last_event_at: datetime | None = None

    @model_validator(mode="after")
    def _state_agrees_with_what_the_table_checks(self) -> "WorkflowDocument":
        if self.activated and self.deactivated_at is not None:
            raise ValueError("deactivated_at is set only while the workflow is off")
        if self.is_explore and self.activated:
            raise ValueError("an explore template is never activated")
        if self.user_id is None and not self.is_explore:
            raise ValueError("only an explore template has no owner")
        step_ids = [step.id for step in self.steps]
        if len(step_ids) != len(set(step_ids)):
            raise ValueError("a workflow lists each step once, by id")
        return self


class WorkflowCreatorInfo(BaseModel):
    """The joined creator's name and picture; absent for a system-owned or deleted creator."""

    name: str | None = None
    picture: str | None = None


class PublicWorkflowRow(WorkflowDocument):
    """A workflow read for the public marketplace: the stored workflow plus its joined creator.

    creator_info and use_case_categories are excluded from serialization, so a row handed
    back as a WorkflowResponse.workflow (the get_public path) emits exactly the Workflow
    shape. The list paths read them to build their cards.
    """

    @property
    def public_slug(self) -> str:
        """The slug its public page lives at; ensure_public_workflow_slug gives every listed row one."""
        if self.slug is None:
            raise RuntimeError(f"public workflow {self.id} has no slug")
        return self.slug

    creator_info: WorkflowCreatorInfo | None = Field(default=None, exclude=True)
    # Set on explore templates only; a community or related row reads as featured.
    use_case_categories: list[str] = Field(default_factory=lambda: ["featured"], exclude=True)


class ExploreTemplate(BaseModel):
    """A curated explore template as seeded: the workflow and the use-case categories it lists under."""

    workflow: WorkflowDocument
    categories: list[str]


class WorkflowUpdate(BaseModel):
    """Partial update for a workflow: the fields the owned-CRUD paths set whole.

    Field-wise trigger writes, counters and the status claim are named repository methods.
    """

    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    description: str | None = None
    prompt: str | None = None
    icon: str | None = None
    icon_color: str | None = None
    steps: list[WorkflowStep] | None = None
    trigger_config: TriggerConfig | None = None
    gate: TriggerGate | None = None
    activated: bool | None = None
    delivery: WorkflowDelivery | None = None
    delivery_channel: NotificationChannel | None = None
    integration_ids: list[str] | None = None
    status: ScheduledTaskStatus | None = None
    error_message: str | None = None
    is_public: bool | None = None
    slug: str | None = None
    created_by: str | None = None
    blocked_on_integrations: list[str] | None = None
    last_playbook_discard: PlaybookDiscard | None = None
    source_conversation_id: str | None = None
    worded_through_seq: Int32 | None = None
    titled_by_gaia: bool | None = None


@dataclass(slots=True, frozen=True)
class SystemWorkflowDefinition:
    """A system workflow's canonical definition, re-applied in full by
    ``WorkflowsRepository.reset_system_workflow``."""

    title: str
    description: str
    prompt: str
    steps: list[WorkflowStep]
    trigger_config: TriggerConfig
    composio_trigger_ids: list[str]
