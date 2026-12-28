from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from enum import Enum, StrEnum
from typing import Annotated, NamedTuple
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.constants.general import MAX_PAGE_NUMBER
from app.constants.todos import (
    GAIA_TRACKED_LABEL,
    TODO_RECURRENCE_SHORTCUTS,
    TODO_UPCOMING_DAYS,
    InboxDeskAsk,
    TodoActivityEvent,
    TodoCompleter,
    WaitingOn,
)
from app.constants.workflows import WorkflowDelivery
from app.models.brief_settings_models import BriefFreeDelivery
from app.models.document_models import UserScopedDocument
from app.models.field_types import DistinctIds, Int32, Int64, IsoDay, NonBlankStr
from app.models.scheduler_models import DeactivationReason
from app.models.trigger_subscription_models import TriggerSubscription, TriggerSubscriptionView
from app.models.workflow_models import WorkflowWithIntegrations
from app.schemas.common import ResponseModel
from app.utils.schedule import validate_recurring_schedule
from app.utils.timezone import Timezone, ValidTimezone


def validate_todo_recurrence(recurrence: str) -> str:
    """Hold a tracked todo's run schedule to the rule: a shortcut, or an acceptable cron.

    Only a tracked todo's recurrence schedules runs; a plain todo's is display-only
    (mobile stores an RRULE there) and is never validated as a schedule.
    """
    if recurrence in TODO_RECURRENCE_SHORTCUTS:
        return recurrence
    return validate_recurring_schedule(recurrence)


class Priority(str, Enum):
    HIGH = "high"  # red
    MEDIUM = "medium"  # yellow
    LOW = "low"  # blue
    NONE = "none"  # no color


class ExternalRefSource(StrEnum):
    """The kind of outside object a todo is about."""

    GMAIL_THREAD = "gmail_thread"
    # A mailbox the Inbox desk triages, keyed by its integration id.
    INBOX_DESK = "inbox_desk"
    # The one todo that learns the user from their connected apps, keyed by APP_LEARNER_REF_ID.
    APP_LEARNER = "app_learner"
    # GAIA's own nightly look back over its day, keyed by DAY_REVIEW_REF_ID.
    DAY_REVIEW = "day_review"

    @property
    def stands_open(self) -> bool:
        """Whether this kind's todo is never finished, so the brief never lists it as work in progress."""
        return self in (
            ExternalRefSource.INBOX_DESK,
            ExternalRefSource.APP_LEARNER,
            ExternalRefSource.DAY_REVIEW,
        )

    @property
    def hidden(self) -> bool:
        """Whether this kind's todo is GAIA's own bookkeeping: no list, count, search or notice shows it."""
        return self is ExternalRefSource.DAY_REVIEW

    @property
    def speaks_under_parent(self) -> bool:
        """Whether a sub-todo of this kind still tells the user itself: a thread's news cannot wait for its parent."""
        return self is ExternalRefSource.GMAIL_THREAD


class ExternalRef(BaseModel):
    """The outside object a todo is about; at most one open todo per user holds a given ref."""

    model_config = ConfigDict(frozen=True)

    source: ExternalRefSource
    id: str = Field(min_length=1)
    # The connected account the object lives in: a Gmail thread id means nothing outside its mailbox.
    account: str | None = None


def default_delivery(
    *, parent_todo_id: str | None, external_ref: ExternalRef | None
) -> BriefFreeDelivery:
    """Say where a todo's runs report when nobody chose: a sub-todo reports to its parent unless its kind speaks."""
    speaks = parent_todo_id is None or (
        external_ref is not None and external_ref.source.speaks_under_parent
    )
    return WorkflowDelivery.NOW if speaks else WorkflowDelivery.SILENT


class SubTask(ResponseModel):
    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: NonBlankStr = Field(
        default_factory=lambda: str(uuid.uuid4()), description="Unique identifier for the subtask"
    )
    title: str = Field(..., description="Title of the subtask")
    completed: bool = Field(default=False, description="Whether the subtask is completed")
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


# Base model with all shared todo fields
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
        description="VFS directory for tracked todos (canvas.md, activity.md, log.md)",
    )
    scheduled_at: datetime | None = Field(
        default=None,
        description="When GAIA should execute this tracked todo",
    )
    recurrence: str | None = Field(
        default=None,
        description=(
            "On a tracked todo, its run schedule: 'daily', 'weekly', 'every_4h', 'every_1h', "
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
        description="IDs of related past tracked todos (institutional memory references)",
    )
    delivery: WorkflowDelivery = Field(
        default=WorkflowDelivery.NOW,
        description=(
            "Where a tracked todo's scheduled or triggered run result goes: now to the "
            "user's chat platform (comms may hold one that can wait for the brief), into "
            "the next brief, or nowhere. Unrelated to the todo being marked completed."
        ),
    )
    reads_only_from_apps: bool = Field(
        default=False,
        description=(
            "On a tracked todo, its runs only read from the user's apps: every tool that "
            "could write to, send from or change one is refused."
        ),
    )


# For creating new todos
class TodoModel(TodoBase):
    """Model for creating todos"""

    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @model_validator(mode="after")
    def tracked_recurrence_is_a_run_schedule(self) -> "TodoModel":
        """Validate the recurrence as a run schedule when this todo is tracked."""
        if self.recurrence and GAIA_TRACKED_LABEL in self.labels:
            validate_todo_recurrence(self.recurrence)
        return self


# For updating todos - all fields optional
class TodoUpdateRequest(BaseModel):
    """Model for updating todos - all fields optional for partial updates"""

    model_config = ConfigDict(from_attributes=True)

    title: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    description: Annotated[str, Field(max_length=2000)] | None = None
    labels: list[str] | None = None
    due_date: datetime | None = None
    due_date_timezone: ValidTimezone | None = None
    priority: Priority | None = None
    project_id: str | None = None
    completed: bool | None = None
    subtasks: list[SubTask] | None = None
    workflow_id: str | None = None
    vfs_path: str | None = None
    scheduled_at: datetime | None = None
    recurrence: str | None = None
    expires_at: datetime | None = None
    delivery: WorkflowDelivery | None = None


# For responses with ID and user_id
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
        description="Read-only; the tracked todo this one is a sub-todo of, set by GAIA",
    )
    sub_todo_count: int = Field(default=0, description="Open sub-todos of this tracked todo")

    @classmethod
    def from_document(
        cls,
        doc: "TodoDocument",
        *,
        workflow_categories: list[str] | None = None,
        pending_approval: PendingApprovalRef | None = None,
        sub_todo_count: int = 0,
    ) -> "TodoResponse":
        """Project a stored ``TodoDocument`` onto the API response shape. The
        tracked-only fields (canvas/log content, retry state) are dropped by
        ``extra="ignore"``; ``workflow_categories``, ``pending_approval`` and
        ``sub_todo_count`` are enrichment, not stored."""
        return cls.model_validate(
            {
                **doc.model_dump(),
                "workflow_categories": workflow_categories or [],
                "pending_approval": pending_approval,
                "sub_todo_count": sub_todo_count,
            }
        )


# Project models
@dataclass(frozen=True)
class TrackedTodoCreation:
    """What create_tracked_todo made: a new todo, or the completed one its ref had, reopened."""

    todo: TodoResponse
    reopened: bool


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


class ProjectCreate(ProjectBase):
    """Model for creating projects"""


class UpdateProjectRequest(BaseModel):
    """Model for updating projects - all fields optional"""

    model_config = ConfigDict(from_attributes=True)

    name: Annotated[str, Field(min_length=1, max_length=100)] | None = None
    description: Annotated[str, Field(max_length=500)] | None = None
    color: Annotated[str, Field(pattern="^#[0-9A-Fa-f]{6}$")] | None = None


class ProjectResponse(ProjectBase):
    """Complete project response"""

    id: str = Field(..., description="Unique identifier")
    user_id: str = Field(..., description="User ID who owns the project")
    is_default: bool = Field(default=False, description="Whether this is the default Inbox project")
    todo_count: int = Field(default=0, description="Number of todos in this project")
    created_at: datetime = Field(..., description="Creation timestamp")
    updated_at: datetime = Field(..., description="Last update timestamp")

    @classmethod
    def from_document(cls, doc: "ProjectDocument", *, todo_count: int = 0) -> "ProjectResponse":
        """Project a stored ``ProjectDocument`` onto the API response shape.

        ``ProjectWithCount`` already carries its ``todo_count``; pass it through so
        the aggregation's count is not silently dropped."""
        return cls.model_validate(
            {**doc.model_dump(), "todo_count": getattr(doc, "todo_count", todo_count)}
        )


# Subtask operations
class SubtaskCreateRequest(BaseModel):
    title: str


class SubtaskUpdateRequest(BaseModel):
    title: str | None = None
    completed: bool | None = None


# Pagination and stats
class PaginationMeta(ResponseModel):
    total: int = Field(..., description="Total number of items")
    page: int = Field(..., description="Current page (1-based)")
    per_page: int = Field(..., description="Items per page")
    pages: int = Field(..., description="Total number of pages")
    has_next: bool = Field(..., description="Whether there's a next page")
    has_prev: bool = Field(..., description="Whether there's a previous page")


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


class TodoListResponse(ResponseModel):
    data: list[TodoResponse]
    meta: PaginationMeta
    stats: TodoStats | None = None


class TodoActivityEntry(BaseModel):
    """One line of a tracked todo's activity.md: an event code recorded, or text GAIA wrote."""

    #: When code recorded it; None for a line GAIA wrote in its own words.
    at: datetime | None = None
    event: TodoActivityEvent | None = None
    #: The event's facts by name, each value as recorded.
    facts: dict[str, str] = Field(default_factory=dict)
    #: A line GAIA wrote, or the detail of an entry recorded before entries were facts.
    text: str | None = None


class TodoCanvasResponse(BaseModel):
    """A tracked todo's notes: canvas.md, and activity.md as its entries."""

    content: str
    activity: list[TodoActivityEntry]


class TodoConversationResponse(BaseModel):
    """The tracked todo's own chat, where its runs execute; kept out of the chat list."""

    conversation_id: str


# Search
class SearchMode(str, Enum):
    TEXT = "text"
    SEMANTIC = "semantic"
    HYBRID = "hybrid"


# due_date_end is inclusive; Postgres keeps microseconds, so one microsecond before a boundary is its last instant.
_LAST_INSTANT_BEFORE = timedelta(microseconds=1)


class DueRange(NamedTuple):
    """An inclusive due-date range, as the list filter's due_date_start and due_date_end take it."""

    start: datetime
    end: datetime


class TodoDayWindow(BaseModel):
    """A user's todo day as UTC instants: today, the upcoming days after it, and the overdue cutoff.

    Today is the user's local calendar day; upcoming is the local days after today;
    an open todo due before today_start is overdue. Every surface buckets todos with this.
    """

    model_config = ConfigDict(frozen=True)

    today_start: datetime
    tomorrow_start: datetime
    upcoming_end: datetime

    @classmethod
    def for_timezone(
        cls, timezone: Timezone, now: datetime, upcoming_days: int = TODO_UPCOMING_DAYS
    ) -> "TodoDayWindow":
        """Build the window around now on the wall clock of timezone."""
        if now.tzinfo is None:
            raise ValueError("TodoDayWindow needs a timezone-aware now")
        local_today = timezone.localize(now).date()

        def local_midnight(days_after_today: int) -> datetime:
            day = local_today + timedelta(days=days_after_today)
            return datetime.combine(day, time.min, tzinfo=timezone.tzinfo).astimezone(UTC)

        return cls(
            today_start=local_midnight(0),
            tomorrow_start=local_midnight(1),
            upcoming_end=local_midnight(1 + upcoming_days),
        )

    @property
    def today(self) -> DueRange:
        return DueRange(self.today_start, self.tomorrow_start - _LAST_INSTANT_BEFORE)

    @property
    def upcoming(self) -> DueRange:
        return DueRange(self.tomorrow_start, self.upcoming_end - _LAST_INSTANT_BEFORE)


class TodoSearchParams(BaseModel):
    q: str | None = None
    mode: SearchMode = Field(default=SearchMode.HYBRID)
    project_id: str | None = None
    completed: bool | None = None
    priority: Priority | None = None
    has_due_date: bool | None = None
    overdue: bool | None = None
    due_date_start: datetime | None = None
    due_date_end: datetime | None = None
    completed_after: datetime | None = None
    labels: list[str] | None = None
    parent_todo_id: str | None = None
    page: int = Field(default=1, ge=1)
    per_page: int = Field(default=50, ge=1, le=100)
    include_stats: bool = Field(default=False)
    day_window: TodoDayWindow | None = Field(
        default=None, description="The user's day; the overdue filter and stats need it"
    )

    @property
    def defaults_to_inbox(self) -> bool:
        """Whether this is the unfiltered main list, which scopes to Inbox; filtered views never do."""
        return not (
            self.project_id
            or self.q
            or self.completed is not None
            or self.priority
            or self.labels
            or self.parent_todo_id
            or self.overdue is not None
            or self.due_date_start
            or self.due_date_end
        )

    @property
    def required_day_window(self) -> TodoDayWindow:
        """The user's day window; raises when a day-relative read was built without one."""
        if self.day_window is None:
            raise ValueError("overdue and include_stats need the user's day_window")
        return self.day_window


class TodoListParams(BaseModel):
    """The query string of GET /todos, bound with Depends() so each field is its own param."""

    model_config = ConfigDict(frozen=True)

    q: str | None = Field(default=None, description="Search query")
    mode: SearchMode = Field(
        default=SearchMode.HYBRID, description="Search mode: text, semantic, or hybrid"
    )
    project_id: str | None = None
    completed: bool | None = None
    priority: Priority | None = None
    has_due_date: bool | None = None
    overdue: bool | None = None
    labels: list[str] | None = None
    parent_todo_id: str | None = Field(
        default=None, description="Only sub-todos of this tracked todo"
    )
    due_after: datetime | None = Field(default=None, description="Due date after this date")
    due_before: datetime | None = Field(default=None, description="Due date before this date")
    due_today: bool = Field(default=False, description="Only todos due on the user's local today")
    due_this_week: bool = Field(
        default=False, description="Only todos due in the 7 local days after today"
    )
    page: int = Field(default=1, ge=1, le=MAX_PAGE_NUMBER)
    per_page: int = Field(default=50, ge=1, le=100)
    include_stats: bool = Field(default=False, description="Include statistics in response")

    @property
    def filters_applied(self) -> list[str]:
        applied = (
            ("query", bool(self.q)),
            ("project", bool(self.project_id)),
            ("completed", self.completed is not None),
            ("priority", bool(self.priority)),
            ("labels", bool(self.labels)),
            ("parent", bool(self.parent_todo_id)),
            ("due_today", self.due_today),
            ("due_this_week", self.due_this_week),
            ("date_range", bool(self.due_after or self.due_before)),
        )
        return [name for name, is_applied in applied if is_applied]

    def to_search_params(self, window: TodoDayWindow) -> TodoSearchParams:
        """Build the service-level search with due_today and due_this_week resolved in the user's day.

        Those flags become the window's today or upcoming range, overriding due_after and due_before.
        """
        due_after, due_before = self.due_after, self.due_before
        if self.due_today:
            due_after, due_before = window.today
        elif self.due_this_week:
            due_after, due_before = window.upcoming

        return TodoSearchParams(
            q=self.q,
            mode=self.mode,
            project_id=self.project_id,
            completed=self.completed,
            priority=self.priority,
            has_due_date=self.has_due_date,
            overdue=self.overdue,
            due_date_start=due_after,
            due_date_end=due_before,
            labels=self.labels,
            parent_todo_id=self.parent_todo_id,
            page=self.page,
            per_page=self.per_page,
            include_stats=self.include_stats,
            day_window=window,
        )


# Bulk operations
class BulkOperationRequest(BaseModel):
    todo_ids: Annotated[list[str], Field(min_length=1, max_length=100)]

    @field_validator("todo_ids")
    @classmethod
    def _each_todo_once(cls, todo_ids: list[str]) -> list[str]:
        """Drop repeated ids, keeping first-seen order, so no consumer counts a todo twice."""
        return list(dict.fromkeys(todo_ids))


class BulkUpdateRequest(BulkOperationRequest):
    updates: TodoUpdateRequest


class BulkMoveRequest(BulkOperationRequest):
    project_id: str


class BulkOperationResponse(BaseModel):
    success: list[str] = Field(default_factory=list)
    # Ids, like ``success``: tracked todos whose completion failed in a bulk complete.
    failed: list[str] = Field(default_factory=list)
    total: int
    message: str


# Workflow generation for a todo — the todo-side view of a linked workflow.


class TodoWorkflowGenerationStatus(str, Enum):
    GENERATING = "generating"
    EXISTS = "exists"


class TodoWorkflowStatus(str, Enum):
    NOT_STARTED = "not_started"
    GENERATING = "generating"
    COMPLETED = "completed"
    FAILED = "failed"


class TodoWorkflowGenerationResponse(ResponseModel):
    """Result of asking for a todo's workflow to be generated."""

    status: TodoWorkflowGenerationStatus
    message: str
    todo_id: str | None = Field(default=None, description="Set when generation was queued")
    workflow: WorkflowWithIntegrations | None = Field(
        default=None, description="Set when a generated workflow already existed"
    )


class TodoWorkflowStatusResponse(ResponseModel):
    """Generation progress and the linked workflow, if any, for one todo."""

    todo_id: str
    has_workflow: bool
    is_generating: bool
    workflow_status: TodoWorkflowStatus
    workflow: WorkflowWithIntegrations | None = None


class InboxDeskState(BaseModel):
    """What the Inbox desk keeps between runs, written only through record_inbox_desk_progress.

    It lives outside canvas.md, so no agent rewriting the canvas can drop it.
    """

    #: Each Gmail account's last processed time, in Unix seconds, keyed by account id.
    processed_at: dict[NonBlankStr, Int64] = Field(default_factory=dict)
    #: Each question the desk asked once, and the ISO day it asked it.
    asked: dict[InboxDeskAsk, IsoDay] = Field(default_factory=dict)


class TrackedTodoHead(BaseModel):
    """A tracked todo's index fields, read without its note bodies.

    updated_at is the row's revision: every write to the todo moves it, so it says
    when the bodies changed.
    """

    id: str
    title: str
    labels: list[str]
    due_date: datetime | None
    due_date_timezone: ValidTimezone | None
    priority: Priority
    project_id: str | None
    completed: bool
    completed_at: datetime | None
    scheduled_at: datetime | None
    recurrence: str | None
    expires_at: datetime | None
    references: DistinctIds
    created_at: datetime
    updated_at: datetime | None


class TodoDocument(UserScopedDocument):
    """A todo as stored in Postgres, its subtasks and watches read from their child tables.

    A superset of TodoResponse: the tracked-todo fields (notes, scheduling, retry) the executor
    reads and writes. The base stamps created_at and updated_at on write.
    """

    title: str
    description: str | None = None
    labels: list[str] = Field(default_factory=list)
    due_date: datetime | None = None
    due_date_timezone: ValidTimezone | None = None
    priority: Priority = Priority.NONE
    project_id: str | None = None
    completed: bool = False
    subtasks: list[SubTask] = Field(default_factory=list)
    workflow_id: str | None = None
    vfs_path: str | None = None
    scheduled_at: datetime | None = None
    recurrence: str | None = None
    gaia_retry_count: Int32 = 0
    expires_at: datetime | None = None
    references: DistinctIds = Field(default_factory=list)
    # Set only through tracked_todo_service, which enforces one level under an open tracked todo.
    parent_todo_id: str | None = None
    delivery: WorkflowDelivery = WorkflowDelivery.NOW
    #: Its runs only read from the user's apps: every app tool that could change anything is refused.
    reads_only_from_apps: bool = False
    #: Why the system paused this tracked todo's runs; None while it runs normally.
    pause_reason: DeactivationReason | None = None
    #: When the system paused it; the repository keeps it with pause_reason.
    paused_at: datetime | None = None
    # A tracked todo's open state: what it waits for until scheduled_at (see open_state.py).
    waiting_on: WaitingOn | None = None
    completed_at: datetime | None = None
    #: Who closed it; None while open, and on completions recorded before it was.
    completed_by: TodoCompleter | None = None

    # Canvas, activity, observations and log bodies for tracked todos live on the document itself.
    canvas_content: str | None = None
    activity_content: str | None = None
    observations_content: str | None = None
    log_content: str | None = None
    trigger_subscriptions: list[TriggerSubscription] = Field(default_factory=list)
    #: The Inbox desk's own state; None on every other todo.
    inbox_desk: InboxDeskState | None = None
    # The chat that created this tracked todo, captured at creation. None for todos
    # created outside a chat (onboarding/REST).
    source_conversation_id: str | None = None
    #: That chat's last log entry when it was made: what the user typed up to there asked for it.
    worded_through_seq: Int32 | None = None
    # Set only at insert, never updated: the unique index keys on it while the todo is open.
    external_ref: ExternalRef | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime | None = None
    #: When the user or GAIA last acted on it: every write but a note repair moves it.
    activity_at: datetime | None = None

    @field_validator("inbox_desk")
    @classmethod
    def _a_desk_with_no_progress_is_no_desk(
        cls, desk: InboxDeskState | None
    ) -> InboxDeskState | None:
        return desk if desk is not None and (desk.processed_at or desk.asked) else None

    @field_validator("trigger_subscriptions")
    @classmethod
    def _watches_in_the_order_they_are_read(
        cls, watches: list[TriggerSubscription]
    ) -> list[TriggerSubscription]:
        return sorted(watches, key=lambda watch: (watch.created_at, watch.id))

    @model_validator(mode="after")
    def _state_agrees_with_what_the_table_checks(self) -> "TodoDocument":
        for children in (self.subtasks, self.trigger_subscriptions):
            ids = [child.id for child in children]
            if len(ids) != len(set(ids)):
                raise ValueError("a todo lists each subtask and each watch once, by id")
        if self.completed != (self.completed_at is not None):
            raise ValueError("completed and completed_at are set together")
        if self.paused_at is not None and self.pause_reason is None:
            raise ValueError("paused_at belongs to a system pause with a pause_reason")
        return self

    @property
    def hidden(self) -> bool:
        """Whether this is GAIA's own bookkeeping, which the user never sees or hears of."""
        return self.external_ref is not None and self.external_ref.source.hidden

    @property
    def runs_once(self) -> bool:
        """Whether nothing will wake this todo again: no recurrence and no watch."""
        return not (self.recurrence or self.trigger_subscriptions)


class TodoUpdate(BaseModel):
    """Partial update for a todo — every settable field, all optional."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    description: str | None = None
    labels: list[str] | None = None
    due_date: datetime | None = None
    due_date_timezone: ValidTimezone | None = None
    priority: Priority | None = None
    project_id: str | None = None
    completed: bool | None = None
    subtasks: list[SubTask] | None = None
    vfs_path: str | None = None
    scheduled_at: datetime | None = None
    recurrence: str | None = None
    gaia_retry_count: Int32 | None = None
    expires_at: datetime | None = None
    references: DistinctIds | None = None
    parent_todo_id: str | None = None
    delivery: WorkflowDelivery | None = None
    reads_only_from_apps: bool | None = None
    pause_reason: DeactivationReason | None = None
    waiting_on: WaitingOn | None = None
    completed_at: datetime | None = None
    completed_by: TodoCompleter | None = None
    canvas_content: str | None = None
    activity_content: str | None = None
    observations_content: str | None = None
    log_content: str | None = None
    source_conversation_id: str | None = None
    worded_through_seq: Int32 | None = None


class ProjectDocument(UserScopedDocument):
    """A project as stored in Postgres. Base stamps created_at/updated_at on write."""

    name: str
    description: str | None = None
    color: str | None = None
    is_default: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime | None = None


class ProjectUpdate(BaseModel):
    """Partial update for a project — user-editable fields, all optional."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    description: str | None = None
    color: str | None = None


class ProjectWithCount(ProjectDocument):
    """A project plus its todo count, produced by the list aggregation."""

    todo_count: int = 0


class TodoCounts(ResponseModel):
    """Dashboard/sidebar counts for a user's todos."""

    inbox: int = 0
    today: int = 0
    upcoming: int = 0
    completed: int = 0
    overdue: int = 0


class TodoPage(BaseModel):
    """A page of todos plus the unpaginated total for the same filter."""

    items: list[TodoDocument] = Field(default_factory=list)
    total: int = 0


@dataclass(frozen=True)
class UpdateFieldInputs:
    """The raw agent-supplied field values for update_tracked_todo, bundled so the
    validator chain that consumes them is one small helper instead of six inline
    guards on the tool body."""

    labels: list[str] | None
    due_date: str | None
    priority: Priority | None
    scheduled_at: str | None
    recurrence: str | None
    expires_at: str | None


class TodoRunContext(NamedTuple):
    """What a run reads beyond its own todo: its parent's rules, sub-todos, past lessons, account."""

    parent_rules: str = ""
    # When the parent runs next, on the user's clock; "" for a todo with no scheduled parent.
    parent_next_run: str = ""
    sub_todos: str = ""
    learnings: str = ""
    # The current name of the account the todo's outside object lives in; "" when it names none.
    ref_account: str = ""
    # The object's account is no longer connected, so the object cannot be reached.
    ref_account_gone: bool = False
