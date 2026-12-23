"""The todo_data card from before to-dos became tasks: nothing writes one, old chats still show it."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.constants.tasks import Priority, TaskDelivery
from app.models.field_types import DistinctIds, Int32, NonBlankStr
from app.models.trigger_configs import SubscriptionTriggerName
from app.models.trigger_gate_models import TriggerGateView
from app.models.trigger_subscription_models import (
    ConditionMatch,
    RepeatCooldown,
    SubscriptionAction,
    SubscriptionCondition,
    SubscriptionResolution,
)
from app.schemas.common import ResponseModel
from app.utils.timezone import ValidTimezone


class TriggerSubscriptionStatus(StrEnum):
    ACTIVE = "active"
    # Set when the integration behind the subscription loses its connection.
    PAUSED = "paused"


class TriggerSubscriptionView(ResponseModel):
    """An event an old to-do was watching for."""

    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: NonBlankStr = Field(default_factory=lambda: str(uuid4()))
    trigger_name: SubscriptionTriggerName
    account_id: str | None = Field(
        default=None,
        description="GAIA id of the one connected account whose events fire it; None for every account",
    )
    conditions: list[SubscriptionCondition] = Field(default_factory=list)
    match: ConditionMatch = Field(
        default=ConditionMatch.ALL,
        description="Whether all conditions must hold (AND) or any one (OR)",
    )
    action: SubscriptionAction
    cooldown_seconds: Int32 = Field(
        default=900,
        ge=0,
        description="Minimum gap between two fires of this subscription",
    )
    repeat_cooldown: RepeatCooldown | None = Field(
        default=None,
        description="Drops an event about a subject that already fired this watch recently",
    )
    resolution: SubscriptionResolution
    composio_trigger_ids: list[str] = Field(
        default_factory=list,
        description="Empty for account-level triggers, which register no instance",
    )
    trigger_data: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Registration-time knobs the payload cannot express (a calendar's "
            "minutes_before_start). Persisted so a resync rebuilds the trigger "
            "with the user's original config instead of resetting to defaults."
        ),
    )
    gate: TriggerGateView | None = Field(
        default=None,
        description="The check a fired event must pass before an EXECUTE subscription runs",
    )
    status: TriggerSubscriptionStatus = TriggerSubscriptionStatus.ACTIVE
    max_fires: Int32 | None = Field(
        default=None,
        ge=1,
        description="The subscription ends after this many fires; None for no limit",
    )
    expires_at: AwareDatetime | None = Field(
        default=None,
        description="When the subscription ends, in UTC; None for never",
    )
    fire_count: Int32 = Field(
        default=0,
        ge=0,
        description="Fires so far; written only by the atomic fire claim",
    )
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class SubTask(ResponseModel):
    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: NonBlankStr = Field(
        default_factory=lambda: str(uuid4()), description="Unique identifier for the subtask"
    )
    title: str = Field(..., description="Title of the subtask")
    completed: bool = Field(default=False, description="Whether the subtask is completed")
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class TodoBase(BaseModel):
    """Base model with shared fields for todos"""

    model_config = ConfigDict(from_attributes=True)

    title: Annotated[str, Field(min_length=1, max_length=200, description="Title of the todo item")]
    description: str | None = Field(
        default=None, max_length=2000, description="Description of the todo item"
    )
    labels: list[str] = Field(
        default_factory=list, max_length=10, description="Labels for categorization"
    )
    due_date: datetime | None = Field(default=None, description="Due date for the todo item")
    due_date_timezone: ValidTimezone | None = Field(
        default=None, description="Timezone for the due date (e.g., 'America/New_York')"
    )
    priority: Priority = Field(default=Priority.NONE, description="Priority level")
    project_id: str | None = Field(default=None, description="Project ID the todo belongs to")
    completed: bool = Field(default=False, description="Whether the todo is completed")
    subtasks: list[SubTask] = Field(
        default_factory=list, max_length=50, description="List of subtasks"
    )
    workflow_id: str | None = Field(default=None, description="ID of the associated workflow")
    vfs_path: str | None = Field(
        default=None,
        description="VFS directory for tasks (canvas.md, activity.md, log.md)",
    )
    scheduled_at: datetime | None = Field(
        default=None,
        description="When GAIA should execute this task",
    )
    recurrence: str | None = Field(
        default=None,
        description=(
            "On a task, its run schedule: 'daily', 'weekly', 'every_4h', 'every_1h', "
            "or a 5-field cron that fires at most once an hour, evaluated in the user's "
            "current timezone (user.timezone). On a plain todo, display-only recurrence "
            "(e.g. an RRULE) that nothing runs."
        ),
    )
    gaia_retry_count: int = Field(
        default=0,
        description="Number of failed execution attempts (managed by system)",
    )
    expires_at: datetime | None = Field(
        default=None,
        description="When this todo becomes irrelevant regardless of completion (LLM-set relevance window)",
    )
    references: DistinctIds = Field(
        default_factory=list,
        description="IDs of related past tasks (institutional memory references)",
    )
    delivery: TaskDelivery = Field(
        default=TaskDelivery.NOW,
        description=(
            "Where a task's scheduled or triggered run result goes: now to the "
            "user's chat platform (comms may hold one that can wait for the brief), into "
            "the next brief, or nowhere. Unrelated to the todo being marked completed."
        ),
    )
    reads_only_from_apps: bool = Field(
        default=False,
        description=(
            "On a task, its runs only read from the user's apps: every tool that "
            "could write to, send from or change one is refused."
        ),
    )


class PendingApprovalRef(BaseModel):
    """A live approval parked against this todo — the UI's jump link to the
    conversation holding the card. Oldest live row wins; terminal rows never
    appear here."""

    approval_id: str = Field(..., description="Ledger approval id (ap_*)")
    conversation_id: str = Field(..., description="Conversation holding the card")


class TodoResponse(TodoBase, ResponseModel):
    """Complete todo response with all fields"""

    id: str = Field(..., description="Unique identifier")
    user_id: str = Field(..., description="User ID who owns the todo")
    created_at: datetime = Field(..., description="Creation timestamp")
    updated_at: datetime = Field(..., description="Last update timestamp")
    completed_at: datetime | None = Field(
        default=None, description="Timestamp when todo was marked complete"
    )
    workflow_categories: list[str] = Field(
        default_factory=list,
        description="Tool categories from linked workflow steps for icon display",
    )
    trigger_subscriptions: list[TriggerSubscriptionView] = Field(
        default_factory=list,
        description="Read-only; subscriptions are written by trigger registration, not by clients",
    )
    pending_approval: PendingApprovalRef | None = Field(
        default=None,
        description="Oldest live approval parked against this todo, if any — the UI's jump link to the card's conversation",
    )
    parent_todo_id: str | None = Field(
        default=None,
        description="Read-only; the task this one is a subtask of, set by GAIA",
    )
    sub_todo_count: int = Field(default=0, description="Open subtasks of this task")


class ProjectBase(BaseModel):
    """Base model for project fields"""

    model_config = ConfigDict(from_attributes=True)

    name: Annotated[str, Field(min_length=1, max_length=100, description="Name of the project")]
    description: str | None = Field(
        default=None, max_length=500, description="Description of the project"
    )
    color: str | None = Field(
        default=None,
        pattern="^#[0-9A-Fa-f]{6}$",
        description="Color code for the project in hex format",
    )


class ProjectResponse(ProjectBase):
    """Complete project response"""

    id: str = Field(..., description="Unique identifier")
    user_id: str = Field(..., description="User ID who owns the project")
    is_default: bool = Field(default=False, description="Whether this is the default Inbox project")
    todo_count: int = Field(default=0, description="Number of todos in this project")
    created_at: datetime = Field(..., description="Creation timestamp")
    updated_at: datetime = Field(..., description="Last update timestamp")


class TodoLabelCount(BaseModel):
    """One label with the number of (incomplete) todos carrying it."""

    name: str
    count: int


class TodoStats(BaseModel):
    total: int = Field(default=0)
    completed: int = Field(default=0)
    pending: int = Field(default=0)
    overdue: int = Field(default=0)
    by_priority: dict[str, int] = Field(default_factory=dict)
    by_project: dict[str, int] = Field(default_factory=dict)
    pending_by_project: dict[str, int] = Field(default_factory=dict)
    completion_rate: float = Field(default=0.0)
    labels: list[TodoLabelCount] | None = None


class TodoCounts(ResponseModel):
    """Dashboard/sidebar counts for a user's todos."""

    inbox: int = 0
    today: int = 0
    upcoming: int = 0
    completed: int = 0
    overdue: int = 0


class TodoCardAction(StrEnum):
    """What the todo tool did, which picks the card's heading."""

    CREATE = "create"
    LIST = "list"
    UPDATE = "update"
    DELETE = "delete"
    SEARCH = "search"
    STATS = "stats"
    SUMMARY = "summary"


class TodoBucket(ResponseModel):
    """One bucket of the summary: its count over every todo, and a capped preview."""

    count: int
    todos: list[TodoResponse]
    has_more: bool


class RecentlyCompletedBucket(ResponseModel):
    """The todos completed today; the summary card never offers to expand it."""

    count: int
    todos: list[TodoResponse]


class SummaryStats(ResponseModel):
    """The summary's productivity counters."""

    total: int
    completed: int
    pending: int
    completed_today: int
    overdue: int
    completion_rate: float


class ProjectCounts(ResponseModel):
    """One project's task tallies in the summary."""

    total: int
    completed: int
    pending: int


class TodosSummary(ResponseModel):
    """The get_todos_summary snapshot; by_project is keyed by project name."""

    today: TodoBucket
    overdue: TodoBucket
    upcoming_week: TodoBucket
    high_priority: TodoBucket
    recently_completed: RecentlyCompletedBucket
    next_deadline: TodoResponse | None
    stats: SummaryStats
    by_project: dict[str, ProjectCounts]


class TodoCardData(ResponseModel):
    """The todo_data card; counts ride with stats, project_completion (percent by project id) with projects."""

    action: TodoCardAction
    message: str
    todos: list[TodoResponse] | None = None
    projects: list[ProjectResponse] | None = None
    project_completion: dict[str, int] | None = None
    stats: TodoStats | None = None
    counts: TodoCounts | None = None
    summary: TodosSummary | None = None
