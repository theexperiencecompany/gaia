"""Tasks as stored, and the parts of one the service reads together."""

from collections.abc import Mapping
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Annotated, Any, Literal, NamedTuple

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue, model_validator

from app.constants.notifications import NotificationChannel
from app.constants.task_work import InboxDeskAsk, TaskCompleter, WaitingOn
from app.constants.tasks import (
    EVERY_WEEKS_MAX,
    TASK_TITLE_MAX_CHARS,
    BlindReason,
    Priority,
    RunCause,
    TaskAssignee,
    TaskDelivery,
    TaskDocumentKind,
    TaskFlag,
    TaskNeed,
    TaskOrigin,
    TriggerKind,
    TriggerSetter,
    TriggerStatus,
    WatchRung,
    WatchTemplate,
    WebhookSigning,
)
from app.models.ask_file_models import AskFile, MadeFile
from app.models.document_models import OwnedDocument
from app.models.external_ref_models import ExternalRef, ExternalRefSource
from app.models.field_types import HexColor, Int32, NonBlankStr
from app.models.hil_models import ApprovalLedgerDocument
from app.models.scheduler_models import DeactivationReason
from app.models.task_ask_models import (
    AskAction,
    AskDraft,
    AskFact,
    AskMail,
    AskOption,
    AskSentMail,
    AskStep,
    AskTime,
    KeptAsk,
    LastAnswer,
    PutOffAsk,
)
from app.models.task_record_models import RunRecord
from app.models.trigger_configs import SubscriptionTriggerName
from app.models.trigger_gate_models import TriggerGate
from app.models.trigger_subscription_models import (
    ConditionMatch,
    RepeatCooldown,
    SubscriptionAction,
    SubscriptionCondition,
    SubscriptionResolution,
)
from app.models.typed_answer import TypedAnswer
from app.models.watch_models import WatchMemory, WatchPick
from app.models.workflow_execution_models import (
    SKIP_END_REASONS,
    RecordedCall,
    RunEndReason,
    RunMode,
    RunPathReason,
    WorkflowExecutionStatus,
)
from app.schemas.common import ResponseModel
from app.utils.timezone import ValidTimezone


class _OwnedRow(OwnedDocument):
    """A user's row under any id: what moved into tasks keeps the one it had, in whatever format."""

    id: NonBlankStr


def _hold(rules: Mapping[str, bool]) -> None:
    """Raise for the first rule the table would refuse the row for."""
    for rule, holds in rules.items():
        if not holds:
            raise ValueError(rule)


class TaskDocument(_OwnedRow):
    """A task's own row."""

    assignee: TaskAssignee
    title: Annotated[NonBlankStr, Field(max_length=TASK_TITLE_MAX_CHARS)]
    body: NonBlankStr | None = None
    priority: Priority = Priority.NONE
    parent_id: NonBlankStr | None = None
    is_reminder: bool = False
    due_on: date | None = None
    due_time: time | None = None
    due_timezone: ValidTimezone | None = None
    due_at: datetime | None = None
    reminded_at: AwareDatetime | None = None
    reminder_count: Annotated[Int32, Field(ge=0)] = 0
    last_done_at: datetime | None = None
    done_until: datetime | None = None
    completed_at: datetime | None = None
    completed_by: TaskCompleter | None = None
    paused_at: datetime | None = None
    pause_reason: DeactivationReason | None = None
    waiting_on: WaitingOn | None = None
    waiting_for: NonBlankStr | None = None
    expires_at: AwareDatetime | None = None
    tidy_asked_at: datetime | None = None
    kept_until: datetime | None = None
    delivery: TaskDelivery = TaskDelivery.NOW
    delivery_channel: NotificationChannel | None = None
    reads_only_from_apps: bool = False
    icon: str | None = None
    icon_color: HexColor | None = None
    flags: list[TaskFlag] = Field(default_factory=list)
    suggestion: NonBlankStr | None = None
    seen_run_id: NonBlankStr | None = None
    origin: TaskOrigin | None = None
    system_key: str | None = None
    source_conversation_id: NonBlankStr | None = None
    #: Where in that chat the user's words end, when GAIA wrote the title; None while it is theirs or our code's.
    worded_through_seq: Int32 | None = None
    #: The title they last gave it, once GAIA has renamed it.
    title_they_wrote: NonBlankStr | None = None
    #: What they last answered it, until they take that back.
    last_answer: LastAnswer | None = None
    external_ref_source: ExternalRefSource | None = None
    external_ref_id: NonBlankStr | None = None
    external_ref_account: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    activity_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @model_validator(mode="after")
    def _agrees_with_itself(self) -> "TaskDocument":
        """Refuse what the table's CHECKs would: half a due date, a wait on something done, and so on."""
        is_gaias = self.assignee is TaskAssignee.GAIA
        _hold(
            {
                "a due date and its zone go together": (self.due_on is None)
                == (self.due_timezone is None),
                "a due time needs its date": self.due_time is None or self.due_on is not None,
                "only a finished task has a finisher": self.completed_by is None
                or self.completed_at is not None,
                "only a paused task has a pause reason": self.pause_reason is None
                or self.paused_at is not None,
                "a finished task waits for nothing": self.completed_at is None
                or self.waiting_on is None,
                "what it waits for needs a wait": self.waiting_for is None
                or self.waiting_on is not None,
                "only a title GAIA replaced is kept": self.title_they_wrote is None
                or self.worded_through_seq is not None,
                "a chat app is only for now": self.delivery_channel is None
                or self.delivery is TaskDelivery.NOW,
                "only GAIA's task waits, reads only, or has an icon or a system key": is_gaias
                or (
                    not (self.waiting_on or self.reads_only_from_apps)
                    and self.icon is None
                    and self.system_key is None
                ),
                "only the user's task rings, is offered help or is ticked": not is_gaias
                or not (self.is_reminder or self.suggestion or self.done_until),
                "a tick lasts until a later time": (self.last_done_at is None)
                == (self.done_until is None)
                and (
                    self.last_done_at is None
                    or self.done_until is None
                    or self.done_until > self.last_done_at
                ),
                "an outside object has its source and id": (self.external_ref_source is None)
                == (self.external_ref_id is None)
                and (self.external_ref_account is None or self.external_ref_id is not None),
            }
        )
        return self

    @property
    def is_live(self) -> bool:
        """Neither done nor switched off, so it may start."""
        return self.completed_at is None and self.paused_at is None


class NextStep(BaseModel):
    """What one of GAIA's tasks waits for, and when GAIA looks at it again if nothing wakes it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    waiting_on: WaitingOn
    #: What it waits for, as the user reads it.
    waiting_for: str | None = None
    check_at: AwareDatetime


class TaskExtras(BaseModel):
    """What GAIA may set on a task it makes, beyond what the form asks the user."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    origin: TaskOrigin = TaskOrigin.APP
    system_key: str | None = None
    source_conversation_id: str | None = None
    external_ref: ExternalRef | None = None
    flags: list[TaskFlag] = Field(default_factory=list)
    waiting_on: WaitingOn | None = None
    waiting_for: str | None = None
    expires_at: AwareDatetime | None = None
    #: The files the task starts out with.
    notes: dict[TaskDocumentKind, str] = Field(default_factory=dict)


class TaskExtrasUpdate(BaseModel):
    """What GAIA may change on a task beyond what the form asks the user; a field left out stays."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    flags: list[TaskFlag] | None = None
    parent_id: str | None = None
    expires_at: AwareDatetime | None = None


class DeskProgress(BaseModel):
    """What the Inbox desk keeps between runs, where no rewrite of its notes can drop it."""

    #: Each Gmail account's last dealt-with second, by account id.
    processed_at: dict[str, int] = Field(default_factory=dict)
    #: Each question it asks only once, and the day it did.
    asked: dict[InboxDeskAsk, date] = Field(default_factory=dict)


class TaskUpdate(BaseModel):
    """The columns an edit may set."""

    model_config = ConfigDict(extra="forbid")

    assignee: TaskAssignee | None = None
    title: str | None = None
    body: str | None = None
    priority: Priority | None = None
    is_reminder: bool | None = None
    due_on: date | None = None
    due_time: time | None = None
    due_timezone: ValidTimezone | None = None
    reminded_at: datetime | None = None
    reminder_count: int | None = None
    last_done_at: datetime | None = None
    done_until: datetime | None = None
    completed_at: datetime | None = None
    completed_by: TaskCompleter | None = None
    paused_at: datetime | None = None
    pause_reason: DeactivationReason | None = None
    waiting_on: WaitingOn | None = None
    waiting_for: str | None = None
    expires_at: AwareDatetime | None = None
    tidy_asked_at: datetime | None = None
    kept_until: datetime | None = None
    delivery: TaskDelivery | None = None
    delivery_channel: NotificationChannel | None = None
    reads_only_from_apps: bool | None = None
    icon: str | None = None
    icon_color: str | None = None
    flags: list[TaskFlag] | None = None
    parent_id: str | None = None
    suggestion: str | None = None
    seen_run_id: str | None = None
    source_conversation_id: str | None = None
    worded_through_seq: Int32 | None = None
    title_they_wrote: str | None = None
    last_answer: LastAnswer | None = None


class WatchSource(BaseModel):
    """Where a watched value is read: an address, a search, or a tool of a connected app."""

    rung: WatchRung
    #: What it is, as it reads: "Billy bookcase".
    label: str
    #: The connected app it reads through, or else the site.
    integration_id: str | None = None
    site: str | None = None
    url: str | None = None
    #: GAIA found this address itself, so it may read another one when this is lost.
    is_found: bool = False
    #: What is searched for, when any site might be the first to say it.
    query: str | None = None
    #: The app's tool that only reads, and what it is asked.
    tool: str | None = None
    arguments: dict[str, JsonValue] = Field(default_factory=dict)
    #: What to read there, as it stood when the watch was made; afterwards its memory holds it.
    pick: WatchPick | None = None

    @property
    def place(self) -> str:
        """Where it reads, as a person would name it."""
        return self.site or self.url or self.label


class WatchCondition(BaseModel):
    """The change asked for; each template reads its own fields."""

    direction: Literal["below", "above"] | None = None
    value: float | None = None
    unit: str | None = None
    #: What a status has to be, or mean, to be told; None is every change of it.
    target: str | None = None
    states: list[str] = Field(default_factory=list)
    #: Reaching one of these ends the watch.
    final_states: list[str] = Field(default_factory=list)
    #: Which new entries of a list count, in the user's own terms; None is every new one.
    counts: str | None = None
    reply_from: str | None = None
    #: When it is what has not happened by then that is told.
    reply_by: AwareDatetime | None = None


class WatchOffer(ResponseModel):
    """Another place that shows the same as the page a user named, which is theirs to choose."""

    source: WatchSource
    #: What it reads there now, as it would stand on the task.
    reads: str


class TaskWatch(ResponseModel):
    """What a watch trigger reads and the last thing it was sure it saw."""

    sentence: str
    template: WatchTemplate
    source: WatchSource
    condition: WatchCondition
    every_minutes: int
    last_value: str | None = None
    #: When it was last proven to be looking at the right thing.
    last_checked_at: datetime | None = None
    blind_reason: BlindReason | None = None
    blind_since: datetime | None = None
    #: Why, in plain words.
    blind_why: str | None = None
    #: When the user was told that GAIA can't see it; None while it can, or before they are.
    blind_told_at: datetime | None = None
    #: Where else the same was found while its own page is out of sight.
    offer: WatchOffer | None = None


class WatchNote(BaseModel):
    """What one check of a watch leaves behind; a field left out stays."""

    model_config = ConfigDict(extra="forbid")

    source: WatchSource | None = None
    every_minutes: int | None = None
    last_value: str | None = None
    last_checked_at: AwareDatetime | None = None
    blind_reason: BlindReason | None = None
    blind_since: AwareDatetime | None = None
    blind_why: str | None = None
    blind_told_at: AwareDatetime | None = None
    offer: WatchOffer | None = None
    #: By when it has to be proven again, or the user hears that GAIA can't see it.
    prove_by: AwareDatetime | None = None
    memory: WatchMemory | None = None
    seen: bytes | None = None


class TaskWebhook(ResponseModel):
    """A webhook trigger's address and signing, never its secret."""

    path_token: str
    signing: WebhookSigning = WebhookSigning.NONE
    last_received_at: datetime | None = None


class WebhookLink(BaseModel):
    """A task's own link as a request to it is checked."""

    trigger_id: str
    user_id: str
    signing: WebhookSigning
    secret_encrypted: str | None = None


class EveryWeeks(NamedTuple):
    """Which weeks a repeat counts: every so many, from one that does."""

    every: int
    #: The Monday of a week that counts.
    since: date

    def until_one_counts(self, day: date) -> timedelta:
        """Return how far the next week that counts is from a day's own; nothing when that one does."""
        weeks = (day - self.since).days // 7
        return timedelta(weeks=-weeks % self.every)


class TaskTriggerDocument(_OwnedRow):
    """One thing that starts or wakes a task, with what its kind adds."""

    task_id: NonBlankStr
    kind: TriggerKind
    set_by: TriggerSetter
    action: SubscriptionAction = SubscriptionAction.EXECUTE
    status: TriggerStatus = TriggerStatus.ACTIVE
    run_at: AwareDatetime | None = None
    cron: NonBlankStr | None = None
    timezone: ValidTimezone | None = None
    every_weeks: Annotated[Int32, Field(ge=1, le=EVERY_WEEKS_MAX)] = 1
    weeks_from: date | None = None
    next_fire_at: AwareDatetime | None = None
    trigger_name: SubscriptionTriggerName | None = None
    integration_id: NonBlankStr | None = None
    account_id: NonBlankStr | None = None
    config: dict[str, Any] | None = None
    provider_trigger_ids: list[str] = Field(default_factory=list)
    resolution: SubscriptionResolution | None = None
    after_task_id: NonBlankStr | None = None
    conditions: list[SubscriptionCondition] = Field(default_factory=list)
    match: ConditionMatch = ConditionMatch.ALL
    gate: TriggerGate | None = None
    repeat_cooldown: RepeatCooldown | None = None
    cooldown_seconds: Annotated[Int32, Field(ge=0)] = 0
    max_fires: Annotated[Int32, Field(gt=0)] | None = None
    expires_at: AwareDatetime | None = None
    fire_count: Annotated[Int32, Field(ge=0)] = 0
    last_event_at: datetime | None = None
    watch: TaskWatch | None = None
    webhook: TaskWebhook | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @property
    def weeks(self) -> EveryWeeks | None:
        """The weeks its cron counts in; None when that is every one."""
        return None if self.weeks_from is None else EveryWeeks(self.every_weeks, self.weeks_from)

    @model_validator(mode="after")
    def _agrees_with_its_kind(self) -> "TaskTriggerDocument":
        """Refuse what the table's CHECKs would: each kind has its own columns and no other's."""
        kind = self.kind
        hears = kind in (TriggerKind.EVENT, TriggerKind.WEBHOOK)
        _hold(
            {
                "only an at trigger has its moment": (kind is TriggerKind.AT)
                == (self.run_at is not None),
                "only a schedule has its cron": (kind is TriggerKind.SCHEDULE)
                == (self.cron is not None),
                "only an event trigger has its event": (kind is TriggerKind.EVENT)
                == (self.trigger_name is not None),
                "only a task trigger follows a task": self.after_task_id is None
                or kind is TriggerKind.TASK,
                "a task never follows itself": self.after_task_id != self.task_id,
                "an account belongs to an app": self.account_id is None
                or self.integration_id is not None,
                "a zone is a cron's": self.timezone is None or self.cron is not None,
                "weeks are skipped from one that counts": (self.every_weeks > 1)
                == (self.weeks_from is not None),
                "only a cron skips weeks": self.weeks_from is None or self.cron is not None,
                "only an event has an app's settings": kind is TriggerKind.EVENT
                or (
                    self.integration_id is None
                    and self.config is None
                    and self.resolution is None
                    and not self.provider_trigger_ids
                ),
                "only what sends a payload is filtered": hears
                or (self.gate is None and not self.conditions and self.repeat_cooldown is None),
                "an ended clock is due no more": self.next_fire_at is None
                or self.status is TriggerStatus.ACTIVE
                or hears
                or kind is TriggerKind.TASK,
            }
        )
        return self


class TaskTriggerUpdate(BaseModel):
    """The columns an edit of a trigger may set."""

    model_config = ConfigDict(extra="forbid")

    status: TriggerStatus | None = None
    run_at: AwareDatetime | None = None
    cron: str | None = None
    timezone: ValidTimezone | None = None
    every_weeks: int | None = None
    weeks_from: date | None = None
    next_fire_at: AwareDatetime | None = None
    after_task_id: str | None = None
    trigger_name: str | None = None
    integration_id: str | None = None
    account_id: str | None = None
    config: dict[str, Any] | None = None
    resolution: SubscriptionResolution | None = None
    conditions: list[SubscriptionCondition] | None = None
    match: ConditionMatch | None = None
    gate: TriggerGate | None = None
    action: SubscriptionAction | None = None
    cooldown_seconds: int | None = None
    repeat_cooldown: RepeatCooldown | None = None
    max_fires: int | None = None
    expires_at: AwareDatetime | None = None
    fire_count: int | None = None
    last_event_at: datetime | None = None


class TaskRunDocument(_OwnedRow):
    """One run of a task."""

    task_id: NonBlankStr
    trigger_id: NonBlankStr | None = None
    cause: RunCause
    status: WorkflowExecutionStatus
    end_reason: RunEndReason | None = None
    scheduled_for: datetime | None = None
    started_at: datetime
    completed_at: datetime | None = None
    duration_seconds: float | None = None
    lease_expires_at: datetime | None = None
    begun_at: datetime | None = None
    attempt: Annotated[Int32, Field(gt=0)] = 1
    retry_of_id: NonBlankStr | None = None
    retry_at: datetime | None = None
    changed_something: bool = True
    summary: str | None = None
    #: What the user was told of it, as they read it; None when nothing was.
    told: str | None = None
    error_message: str | None = None
    trace: list[RecordedCall] = Field(default_factory=list)
    conversation_id: NonBlankStr | None = None
    delivery: TaskDelivery | None = None
    run_mode: RunMode = RunMode.AGENT
    playbook_id: NonBlankStr | None = None
    playbook_reason: RunPathReason | None = None
    #: The words of a repeating task it did whole, so its playbook is only written from such runs.
    task_hash: str | None = None

    @model_validator(mode="after")
    def _agrees_with_its_status(self) -> "TaskRunDocument":
        """Refuse what the table's CHECKs would: a live run with an end, a skip without its reason."""
        is_running, is_skipped = self.status == "running", self.status == "skipped"
        _hold(
            {
                "a run is over once it has an end": is_running == (self.completed_at is None),
                "only a live run is leased": is_running == (self.lease_expires_at is not None),
                "only a run that did not work says why": (self.status in ("running", "success"))
                == (self.end_reason is None),
                "only the user stops a run": (self.status == "stopped")
                == (self.end_reason is RunEndReason.STOPPED_BY_USER),
                "a skip has a skip's reason": is_skipped == (self.end_reason in SKIP_END_REASONS),
                "a retry is a later try of another run": self.retry_of_id is None
                or (self.attempt > 1 and self.retry_of_id != self.id),
                "only a harmless failure is retried": self.retry_at is None
                or (self.status == "failed" and not self.changed_something),
            }
        )
        return self


class TaskRunUpdate(BaseModel):
    """What moves a run on: a worker taking it, its signs of life, and its end."""

    model_config = ConfigDict(extra="forbid")

    status: WorkflowExecutionStatus | None = None
    end_reason: RunEndReason | None = None
    completed_at: datetime | None = None
    lease_expires_at: datetime | None = None
    begun_at: datetime | None = None
    retry_at: datetime | None = None
    changed_something: bool | None = None
    summary: str | None = None
    #: What the user was told of it, as they read it; None when nothing was.
    told: str | None = None
    error_message: str | None = None
    trace: list[RecordedCall] | None = None
    conversation_id: str | None = None
    delivery: TaskDelivery | None = None
    run_mode: RunMode | None = None
    playbook_id: str | None = None
    playbook_reason: RunPathReason | None = None
    task_hash: str | None = None


class DueTrigger(BaseModel):
    """A trigger whose time has come, and the zone its cron reads its clock in."""

    id: str
    task_id: str
    user_id: str
    timezone: ValidTimezone | None = None


class TaskEventDocument(_OwnedRow):
    """An event or an answer waiting for a run, or one a run has dealt with."""

    trigger_id: NonBlankStr | None = None
    task_id: NonBlankStr
    event_key: NonBlankStr
    payload: dict[str, Any] | None = None
    received_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    ready_at: AwareDatetime | None = None
    interrupts_because: str | None = None
    tries: Int32 = 0
    run_id: NonBlankStr | None = None
    handled_at: datetime | None = None

    @model_validator(mode="after")
    def _keeps_what_a_run_needs(self) -> "TaskEventDocument":
        """Refuse what the table's CHECKs would: a waiting event without its payload, an answer without its time."""
        _hold(
            {
                "an answer has its own time": self.trigger_id is not None
                or self.ready_at is not None,
                "an event keeps its payload until handled": (self.handled_at is None)
                == (self.payload is not None),
            }
        )
        return self


class TaskEventUpdate(BaseModel):
    """No field is settable by update: an event moves only through its repository's named writes."""

    model_config = ConfigDict(extra="forbid")


class TaskAnswer(BaseModel):
    """What the user gave a task that waited for them, or its fixed job left to do, as its run is told it."""

    model_config = ConfigDict(frozen=True)

    note: str
    #: The chat whose run asked, which goes on from there; None starts a run of its own.
    conversation_id: str | None = None
    #: What was approved, in a line its chat shows; None for any other answer.
    approved: str | None = None
    #: The call a plain yes lets run. It is made before anyone goes on, and note then says what it was.
    approval_id: str | None = None
    #: The question a run asked and what they typed to it, theirs for the run that goes on with it.
    answered: TypedAnswer | None = None
    #: What stood beside a question no run asked, for the one that starts on its answer knowing nothing of it.
    shown: str | None = None
    #: The task's fixed job found it does not do this itself; note is the whole of the agent's brief.
    is_left_over: bool = False
    #: Nobody waits for what comes of it, so the user hears of it with their next brief.
    can_wait: bool = False

    @property
    def is_for_agent(self) -> bool:
        """Whether GAIA's agent goes on with it, on a task a fixed job otherwise does."""
        return self.is_left_over or self.conversation_id is not None

    def goes_with(self, first: "TaskAnswer") -> bool:
        """Whether the run that goes on with first can take this too; what they typed keeps a run of its own."""
        same_chat = (
            self.conversation_id is not None and self.conversation_id == first.conversation_id
        )
        return same_chat and self.answered is None and first.answered is None


class RunResult(BaseModel):
    """How a run ended, as whoever ran it saw it."""

    model_config = ConfigDict(frozen=True)

    status: Literal["success", "failed", "stopped", "skipped"]
    end_reason: RunEndReason | None = None
    changed_something: bool = True
    summary: str | None = None
    error_message: str | None = None
    trace: list[RecordedCall] = Field(default_factory=list)
    conversation_id: str | None = None
    #: How the user heard about it; None when there was nothing to tell.
    delivery: TaskDelivery | None = None
    #: What it told them, as they read it; None when there was nothing to tell.
    told: str | None = None
    #: The files, artifacts and images it made.
    made: list[MadeFile] = Field(default_factory=list)
    #: What carried it; None leaves what the run already says.
    run_mode: RunMode | None = None
    #: It stopped to wait for the user, so nothing that follows the task starts yet.
    is_waiting: bool = False
    #: How the run leaves the task, written when it closes; None when it did not say.
    record: RunRecord | None = None
    #: What the task was about is gone, so it ends with this run.
    ends_task: bool = False
    #: When a skipped run's one-time start or events are tried again; None leaves them for the resume.
    again_at: AwareDatetime | None = None


class LatestRun(BaseModel):
    """A task's newest run, without its trace, and how many there have been."""

    task_id: str
    id: str
    status: str
    started_at: datetime
    completed_at: datetime | None = None
    #: What came of it; of one that failed, why, in words the user reads.
    summary: str | None = None
    changed_something: bool = True
    #: When a failed one is tried again.
    retry_at: datetime | None = None
    run_count: int


class ChecklistItem(ResponseModel):
    """One line of a task's checklist."""

    id: str
    title: str
    completed: bool = False


class TaskApp(ResponseModel):
    """An app a task uses, and whether the user has it connected right now."""

    integration_id: str
    name: str
    is_connected: bool
    #: It was connected and stopped being, so it asks to be connected again.
    is_expired: bool


class TaskAsk(BaseModel):
    """What GAIA is asking the user before it goes on."""

    task_id: str
    kind: TaskNeed
    id: str
    prompt: str
    #: What GAIA does once they allow it; each is allowed or refused by itself.
    actions: list[AskAction] = Field(default_factory=list)
    #: Every mail they had said yes to, when one of them reached nobody; that one first.
    mails: list[AskSentMail] = Field(default_factory=list)
    choices: list[str] = Field(default_factory=list)
    asked_at: datetime
    #: One sentence on what it is about; None when only the question is known.
    happened: str | None = None
    because: str | None = None
    mail: AskMail | None = None
    facts: list[AskFact] = Field(default_factory=list)
    draft: AskDraft | None = None
    #: What GAIA made, when it is there to be read.
    result: str | None = None
    #: The app it came from or acts in, by its integration id.
    app: str | None = None
    #: What GAIA has or did so far, when it stopped to ask.
    found: str | None = None
    options: list[AskOption] = Field(default_factory=list)
    #: How long the thing takes, when the answer is a time for it in the user's calendar.
    takes_minutes: int | None = None
    #: What GAIA made that is to be looked at with it; what an action sends is on that action.
    files: list[AskFile] = Field(default_factory=list)
    #: A yes binds the user to something.
    commits: bool = False
    #: The app whose sign-in answers it.
    connects: str | None = None
    #: Why the last yes did not go out.
    problem: str | None = None
    #: The answer is no use after this; None when it can wait.
    answer_by: datetime | None = None
    #: Nobody answered in time. An answer still counts, and GAIA can ask again with what holds now.
    is_missed: bool = False
    #: What the user asked back in place of an answer, while GAIA looks into it.
    asked_back: str | None = None


class AskElsewhere(ResponseModel):
    """Where a watch could look instead of the page it can't see."""

    model_config = ConfigDict(frozen=True)

    site: str
    url: str
    #: What it reads there now.
    reads: str


class TaskPast(BaseModel):
    """What already happened on a task: its newest runs, what the user allowed, refused and answered."""

    runs: list[TaskRunDocument] = Field(default_factory=list)
    decided: list[ApprovalLedgerDocument] = Field(default_factory=list)
    answered: list[AskStep] = Field(default_factory=list)
    #: The message an earlier question of it was about.
    mail: AskMail | None = None


class TaskProgress(ResponseModel):
    """How much of a task's checklist and subtasks is done."""

    done: int = 0
    total: int = 0


class TaskLink(ResponseModel):
    """Another task, as a link."""

    id: str
    title: str


class TaskNote(ResponseModel):
    """A file GAIA keeps about a task."""

    kind: TaskDocumentKind
    body: str
    updated_at: datetime


class TaskSearchText(BaseModel):
    """What a task is searched by, and when any of it last changed."""

    task_id: str
    user_id: str
    text: str
    revision: datetime


class TaskCarryingOut(ResponseModel):
    """How far GAIA is with several calls the user said yes to together."""

    done: int
    of: int
    are_mails: bool = Field(description="Each of them sends a mail")


class TaskParts(BaseModel):
    """What a list needs about each of its tasks, keyed by task id."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    triggers: dict[str, list[TaskTriggerDocument]]
    apps: dict[str, list[TaskApp]]
    asks: dict[str, TaskAsk]
    #: The ones the user just answered, which GAIA is about to go on with.
    answered: set[str]
    #: The ones they answered with no AI usage left to go on with.
    out_of_usage: set[str]
    #: When GAIA goes on again with an answer, or a change it saw, that a run failed over.
    given_back: dict[str, datetime]
    #: What happened before each ask, for the story its page tells.
    pasts: dict[str, TaskPast]
    #: The replies GAIA is about to send by itself.
    going_out: dict[str, KeptAsk]
    #: Where the user is, for the days an ask names.
    zone: tzinfo
    #: What the user is not to be asked yet, and when anything else could be put off to.
    put_off: dict[str, PutOffAsk]
    times: list[AskTime]
    progress: dict[str, TaskProgress]
    runs: dict[str, LatestRun]
    #: How far a run is with the calls they said yes to, by the run.
    carrying_out: dict[str, TaskCarryingOut]
    parents: dict[str, str]
