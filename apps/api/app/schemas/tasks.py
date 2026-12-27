"""What the tasks page sends and reads."""

from datetime import date, datetime, time as wall_clock
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    model_validator,
)

from app.constants.hil import ApprovalDecision
from app.constants.notifications import NotificationChannel
from app.constants.tasks import (
    EVERY_WEEKS_MAX,
    TASK_APPROVALS_AT_ONCE,
    TASK_BODY_MAX_CHARS,
    TASK_CHECKLIST_MAX,
    TASK_OPEN_MAX,
    TASK_TITLE_MAX_CHARS,
    TASK_TRIGGERS_MAX,
    WATCH_SLOWEST_MINUTES,
    AfterFailure,
    AskGroup,
    Priority,
    RunCause,
    TaskAssignee,
    TaskDelivery,
    TaskFlag,
    TaskNeed,
    TaskOrigin,
    TaskState,
    TriggerKind,
    TriggerSetter,
    TriggerStatus,
    WatchTemplate,
    WebhookSigning,
)
from app.models.ask_file_models import AskFile
from app.models.scheduler_models import DeactivationReason
from app.models.task_ask_models import (
    AskAction,
    AskDraft,
    AskFact,
    AskMail,
    AskOption,
    AskSentMail,
    AskStep,
    AskWays,
    LastAnswer,
    LinkAnswer,
)
from app.models.task_models import (
    AskElsewhere,
    ChecklistItem,
    TaskApp,
    TaskCarryingOut,
    TaskLink,
    TaskNote,
    TaskProgress,
    TaskWatch,
    TaskWebhook,
    WatchCondition,
    WatchSource,
)
from app.models.trigger_gate_models import GateCondition
from app.models.trigger_subscription_models import (
    ConditionMatch,
    RepeatCooldown,
    SubscriptionAction,
    SubscriptionCondition,
)
from app.models.workflow_execution_models import RunEndReason
from app.schemas.common import ResponseModel
from app.utils.schedule import RecurringSchedule, names_only_weekdays
from app.utils.timezone import ValidTimezone

_Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=TASK_TITLE_MAX_CHARS)
]
_Body = Annotated[str, StringConstraints(max_length=TASK_BODY_MAX_CHARS)]
_OwnWords = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=TASK_BODY_MAX_CHARS),
]
_LeftOutFiles = Annotated[
    list[str],
    Field(
        max_length=TASK_APPROVALS_AT_ONCE,
        description="With a yes, the files it goes without, by their ids on the ask",
    ),
]
_Color = Annotated[str, StringConstraints(to_lower=True, pattern=r"^#[0-9a-fA-F]{6}$")]


# ---- what the page sends ----


class DueInput(BaseModel):
    """The day a task is due, and the time when it has one. No timezone means the user's own."""

    model_config = ConfigDict(extra="forbid")

    on: date
    time: wall_clock | None = None
    timezone: ValidTimezone | None = None


class _TriggerInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_fires: int | None = Field(default=None, ge=1)
    expires_at: AwareDatetime | None = None


class AtTriggerInput(_TriggerInput):
    """Start once, at a moment."""

    kind: Literal[TriggerKind.AT] = TriggerKind.AT
    run_at: AwareDatetime


class ScheduleTriggerInput(_TriggerInput):
    """Start on a cron. No timezone follows the user as they travel."""

    kind: Literal[TriggerKind.SCHEDULE] = TriggerKind.SCHEDULE
    cron: RecurringSchedule
    timezone: ValidTimezone | None = None
    every_weeks: int = Field(
        default=1,
        ge=1,
        le=EVERY_WEEKS_MAX,
        description="2 starts it every other week; more than 1 needs a cron of weekdays alone",
    )
    weeks_from: date | None = Field(
        default=None,
        description="A day of a week that counts, or the first day it may start; null counts from its next time",
    )

    @model_validator(mode="after")
    def _weeks_are_skipped_between_weekdays(self) -> Self:
        if self.every_weeks > 1 and not names_only_weekdays(self.cron):
            raise ValueError("every_weeks needs a cron that names weekdays alone")
        return self


class FollowTriggerInput(_TriggerInput):
    """Start when another of the user's tasks finishes."""

    kind: Literal[TriggerKind.TASK] = TriggerKind.TASK
    after_task_id: str


class EventTriggerInput(_TriggerInput):
    """Start when something happens in a connected app."""

    kind: Literal[TriggerKind.EVENT] = TriggerKind.EVENT
    trigger_name: str
    config: dict[str, Any] = Field(
        default_factory=dict,
        description="The event's own settings, as its app's trigger lists them",
    )
    account_id: str | None = Field(
        default=None, description="Only this connected account; null for every one of them"
    )
    conditions: list[SubscriptionCondition] = Field(default_factory=list, max_length=20)
    match: ConditionMatch = ConditionMatch.ALL
    only_if: GateCondition | None = Field(
        default=None, description="A condition in words; GAIA checks each event against it"
    )
    action: SubscriptionAction = Field(
        default=SubscriptionAction.EXECUTE,
        description="Run the task, mark it done, or only tell the user",
    )
    cooldown_seconds: int = Field(default=0, ge=0)
    repeat_cooldown: RepeatCooldown | None = Field(
        default=None, description="Hold off events about the same thing for a while"
    )


class WebhookTriggerInput(_TriggerInput):
    """Start when another service calls the task's own link."""

    kind: Literal[TriggerKind.WEBHOOK] = TriggerKind.WEBHOOK
    signing: WebhookSigning = WebhookSigning.NONE
    secret: str | None = Field(
        default=None,
        min_length=8,
        max_length=200,
        description="The secret the other service signs with, which GAIA never shows again",
    )


class WatchTriggerInput(_TriggerInput):
    """Start when something GAIA keeps an eye on changes the way the user asked."""

    kind: Literal[TriggerKind.WATCH] = TriggerKind.WATCH
    sentence: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    template: WatchTemplate
    source: WatchSource
    condition: WatchCondition
    every_minutes: int = Field(ge=1, le=WATCH_SLOWEST_MINUTES)


class WatchReadRequest(BaseModel):
    """A sentence to make a watch of, and the page it is about when the user gave one."""

    model_config = ConfigDict(extra="forbid")

    sentence: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    url: str | None = Field(default=None, max_length=2000)


class WatchReadResponse(ResponseModel):
    """What GAIA made of the sentence: a watch to confirm, one question, or why it can't."""

    watch: WatchTriggerInput | None = None
    reading: str | None = Field(default=None, description="What it says right now")
    question: str | None = None
    trouble: str | None = None


TriggerInput = Annotated[
    AtTriggerInput
    | ScheduleTriggerInput
    | FollowTriggerInput
    | EventTriggerInput
    | WebhookTriggerInput
    | WatchTriggerInput,
    Field(discriminator="kind"),
]


class TaskCreateRequest(BaseModel):
    """A new task, theirs or GAIA's."""

    model_config = ConfigDict(extra="forbid")

    title: _Title
    body: _Body | None = None
    assignee: TaskAssignee = TaskAssignee.USER
    priority: Priority = Priority.NONE
    parent_id: str | None = None
    is_reminder: bool = False
    due: DueInput | None = None
    triggers: list[TriggerInput] = Field(default_factory=list, max_length=TASK_TRIGGERS_MAX)
    checklist: list[_Title] = Field(default_factory=list, max_length=TASK_CHECKLIST_MAX)
    app_ids: list[str] = Field(default_factory=list, max_length=50)
    delivery: TaskDelivery = TaskDelivery.NOW
    delivery_channel: NotificationChannel | None = None
    reads_only_from_apps: bool = False
    icon: str | None = Field(default=None, max_length=64)
    icon_color: _Color | None = None
    starts_now: bool = Field(
        default=False,
        description="Run it right away, for one GAIA is handed with nothing to wait for",
    )


class TaskUpdateRequest(BaseModel):
    """An edit: a field left out stays, a field sent as null is cleared."""

    model_config = ConfigDict(extra="forbid")

    title: _Title | None = None
    body: _Body | None = None
    assignee: TaskAssignee | None = None
    priority: Priority | None = None
    is_reminder: bool | None = None
    due: DueInput | None = None
    app_ids: list[str] | None = Field(default=None, max_length=50)
    delivery: TaskDelivery | None = None
    delivery_channel: NotificationChannel | None = None
    reads_only_from_apps: bool | None = None
    icon: str | None = Field(default=None, max_length=64)
    icon_color: _Color | None = None
    dismisses_suggestion: bool = Field(default=False, description="Drop GAIA's suggestion")
    is_done: bool | None = Field(default=None, description="Tick it, or open it again")
    is_paused: bool | None = Field(default=None, description="Switch it off, or back on")
    seen_run_id: str | None = None


class TaskSnoozeRequest(BaseModel):
    """Which ring of a reminder to put off."""

    model_config = ConfigDict(extra="forbid")

    notification_id: Annotated[
        str,
        StringConstraints(min_length=1),
        Field(description="The notification the reminder arrived as"),
    ]


class TaskDecideRequest(BaseModel):
    """The user's yes or no to what a task stopped at."""

    model_config = ConfigDict(extra="forbid")

    approval_ids: list[str] = Field(min_length=1, max_length=TASK_APPROVALS_AT_ONCE)
    decision: ApprovalDecision
    words: _OwnWords | None = Field(
        default=None,
        description="What the one approval says, in their own words; null leaves it as shown",
    )
    words_for: dict[str, _OwnWords] = Field(
        default_factory=dict,
        description="The same for several: the words of each approval they changed, by its id",
    )
    without_files: _LeftOutFiles = Field(default_factory=list)

    @model_validator(mode="after")
    def _words_are_for_a_yes(self) -> Self:
        if self.words is not None and len(self.approval_ids) > 1:
            raise ValueError("words are for one approval; words_for says which of several")
        if self.decision == "deny" and (
            self.words is not None or self.words_for or self.without_files
        ):
            raise ValueError("own words and files left out go with a yes")
        if not self.words_for.keys() <= set(self.approval_ids):
            raise ValueError("words_for names an approval that is not decided here")
        return self


class TaskRewriteRequest(BaseModel):
    """What to change in a text GAIA wrote, before the user says yes to it."""

    model_config = ConfigDict(extra="forbid")

    text: _OwnWords = Field(description="The text as it stands now")
    change: _OwnWords = Field(description="What to change, as they would say it")
    to: str | None = Field(default=None, max_length=300, description="Who it goes to")
    approval_ids: list[str] = Field(
        default_factory=list,
        max_length=TASK_APPROVALS_AT_ONCE,
        description="The approvals their words are about, should they be no change to a text",
    )


class TaskRewriteResponse(ResponseModel):
    """The text with the change made."""

    text: str | None = Field(
        description="Null when what they wrote was no change: a question, or something else to do"
    )
    is_answered: bool = Field(
        default=False,
        description="It was a question about it: the answer stands under it, and it waits as it did. "
        "Otherwise GAIA goes on with what they wrote instead",
    )


class LinkAnswerResponse(ResponseModel):
    """What became of the card that was answered."""

    is_still_asked: bool = Field(
        description="They asked something back, so the card stays with what GAIA replies"
    )


class LinkAnswerRequest(BaseModel):
    """An answer to what a task asks, from its page or from a card opened from a message."""

    model_config = ConfigDict(extra="forbid")

    answer: LinkAnswer
    approval_ids: list[str] = Field(
        default_factory=list,
        max_length=TASK_APPROVALS_AT_ONCE,
        description="The approvals it is for; empty for all the task waits on",
    )
    words: _OwnWords | None = Field(
        default=None,
        description="With a yes, the text in their own words; with say, what they tell GAIA",
    )
    words_for: dict[str, _OwnWords] = Field(
        default_factory=dict,
        description="With a yes to several, the words of each approval they changed, by its id",
    )
    without_files: _LeftOutFiles = Field(default_factory=list)
    at: AwareDatetime | None = Field(
        default=None,
        description="With later, when to ask again; null is tomorrow morning",
    )

    @model_validator(mode="after")
    def _words_fit_the_answer(self) -> Self:
        if self.at is not None and self.answer is not LinkAnswer.LATER:
            raise ValueError("a time goes with later")
        if self.answer is LinkAnswer.SAY and self.words is None:
            raise ValueError("say needs words")
        if self.answer is not LinkAnswer.YES and (self.words_for or self.without_files):
            raise ValueError("own words and files left out go with a yes")
        if self.answer is LinkAnswer.YES and self.words and len(self.approval_ids) > 1:
            raise ValueError("words are for one approval; words_for says which of several")
        if not self.words_for.keys() <= set(self.approval_ids):
            raise ValueError("words_for names an approval that is not answered here")
        return self


class ChecklistItemCreateRequest(BaseModel):
    """A new line at the end of a task's checklist."""

    model_config = ConfigDict(extra="forbid")

    title: _Title


class ChecklistItemUpdateRequest(BaseModel):
    """A change to one line: its words, its tick, or where it stands, counted from 0."""

    model_config = ConfigDict(extra="forbid")

    title: _Title | None = None
    completed: bool | None = None
    position: int | None = Field(default=None, ge=0)


# ---- what the page reads ----


class TaskTriggerResponse(ResponseModel):
    """One thing that starts or wakes the task."""

    id: str
    kind: TriggerKind
    set_by: TriggerSetter = Field(
        description="The user's is the task's When; GAIA's is what it is waiting for"
    )
    status: TriggerStatus
    run_at: datetime | None = None
    cron: str | None = None
    timezone: ValidTimezone | None = None
    every_weeks: int = Field(default=1, description="2 when it comes every other week")
    weeks_from: date | None = Field(
        default=None, description="The Monday of a week that counts, when some are skipped"
    )
    next_fire_at: datetime | None = None
    trigger_name: str | None = None
    integration_id: str | None = Field(default=None, description="The app its event comes from")
    account_id: str | None = None
    config: dict[str, JsonValue] | None = None
    conditions: list[SubscriptionCondition] = Field(default_factory=list)
    match: ConditionMatch = ConditionMatch.ALL
    action: SubscriptionAction = SubscriptionAction.EXECUTE
    cooldown_seconds: int = 0
    repeat_cooldown: RepeatCooldown | None = None
    after_task_id: str | None = None
    only_if: str | None = None
    max_fires: int | None = None
    fire_count: int = 0
    expires_at: datetime | None = None
    watch: TaskWatch | None = None
    webhook: TaskWebhook | None = None
    webhook_url: str | None = Field(
        default=None, description="The address another service calls to start the task"
    )


class TaskLatestRun(ResponseModel):
    """The task's newest run."""

    id: str
    status: str
    started_at: datetime
    summary: str | None = None


class TaskFailure(ResponseModel):
    """The task's newest run, when it did not work: why, and what GAIA does about it."""

    run_id: str
    at: datetime = Field(description="When it broke off")
    why: str | None = Field(
        default=None,
        description="Why, as a sentence the user reads; null when only that it didn't work is known",
    )
    after: AfterFailure = Field(description="What GAIA does next by itself")
    after_at: datetime | None = Field(
        default=None, description="When it does that; null when it has no time or does nothing"
    )
    may_be_half_done: bool = Field(
        description="Whether it may have sent or changed something before it broke off"
    )
    is_unseen: bool = Field(description="Whether the user has yet to open it")


class TaskAskResponse(ResponseModel):
    """What waits for the user on a task, in the words the list, the page and a message all show."""

    kind: TaskNeed
    group: AskGroup = Field(description="What they have to do about it")
    id: str
    happened: str | None = Field(
        default=None, description="One sentence on what it is about; null when only prompt is known"
    )
    prompt: str = Field(description="The question they are asked")
    asked_at: datetime | None = Field(
        default=None, description="When GAIA asked; null for what only has to be put right"
    )
    because: str | None = Field(default=None, description="Why GAIA wrote or asks it this way")
    mail: AskMail | None = Field(default=None, description="The mail it is about, as it came in")
    app: str | None = Field(
        default=None, description="The id of the app it came from or acts in, for its mark"
    )
    story: list[AskStep] = Field(
        default_factory=list, description="What led to it, oldest first, each step a line"
    )
    talk: list[AskStep] = Field(
        default_factory=list,
        description="What they asked about it and what GAIA answered, oldest first",
    )
    found: str | None = Field(
        default=None, description="What GAIA has or did before it asked, as markdown"
    )
    options: list[AskOption] = Field(
        default_factory=list, description="The choices side by side, when facts tell them apart"
    )
    facts: list[AskFact] = Field(
        default_factory=list, description="What in it they can check, with where it was read"
    )
    draft: AskDraft | None = Field(
        default=None, description="The mail that goes out when they say yes"
    )
    result: str | None = Field(
        default=None, description="What GAIA made for them to read, as markdown"
    )
    files: list[AskFile] = Field(
        default_factory=list,
        description="What GAIA made to look at with it; what an action sends is on that action",
    )
    commits: bool = Field(
        default=False, description="Whether a yes agrees to or promises something in their name"
    )
    connects: str | None = Field(
        default=None, description="The id of the app they have to sign in to"
    )
    connects_name: str | None = Field(
        default=None, description="What that app is called, as they know it"
    )
    after: str | None = Field(default=None, description="What GAIA does once they did")
    problem: str | None = Field(default=None, description="Why their last yes did not go out")
    actions: list[AskAction] = Field(
        default_factory=list,
        description="What a yes allows, each to be allowed or refused by itself",
    )
    choices: list[str]
    takes_minutes: int | None = Field(
        default=None,
        description="How long the thing takes when the answer is a time for it, so any time they are free can be picked",
    )
    answer_by: datetime | None = Field(
        default=None, description="The answer is no use after this; null when it can wait"
    )
    is_missed: bool = Field(
        default=False, description="Nobody answered in time; an answer still counts"
    )
    asked_back: str | None = Field(
        default=None, description="What they asked back, while GAIA looks into it"
    )
    elsewhere: AskElsewhere | None = Field(
        default=None, description="Where a watch could look instead of the page it can't see"
    )
    mails: list[AskSentMail] = Field(
        default_factory=list,
        description="Every mail they had said yes to, when one reached nobody; those that did not first",
    )
    ways: AskWays = Field(default_factory=AskWays, description="How it can be answered")


class TaskGoingOut(ResponseModel):
    """A reply GAIA sends by itself in a moment, unless the user stops it."""

    to: str = Field(description="Who it goes to, as they are called in a sentence")
    body: str
    at: datetime


class TaskResponse(ResponseModel):
    """A task as a row of the page: everything the list shows, already worked out."""

    id: str
    title: str
    assignee: TaskAssignee
    state: TaskState
    needs: TaskNeed | None = None
    priority: Priority
    is_reminder: bool
    is_repeating: bool
    parent_id: str | None = None
    parent_title: str | None = None
    due_on: date | None = None
    due_time: wall_clock | None = None
    due_at: datetime | None = None
    delivery: TaskDelivery | None = Field(
        default=None,
        description="How the user will hear about it; null when there is no moment to",
    )
    delivery_channel: NotificationChannel | None = None
    icon: str | None = None
    icon_color: str | None = None
    flags: list[TaskFlag]
    triggers: list[TaskTriggerResponse]
    apps: list[TaskApp]
    progress: TaskProgress
    waiting_for: str | None = None
    pause_reason: DeactivationReason | None = None
    latest_run: TaskLatestRun | None = None
    failure: TaskFailure | None = Field(
        default=None, description="Set while the newest run did not work and nothing newer runs"
    )
    run_count: int = 0
    ask: TaskAskResponse | None = Field(
        default=None, description="What waits for the user on it; null when nothing does"
    )
    asks_again_at: datetime | None = Field(
        default=None, description="When it asks again what they put off; null when nothing is"
    )
    going_out: TaskGoingOut | None = Field(
        default=None, description="The reply on its way out with no yes asked; null when none is"
    )
    carrying_out: TaskCarryingOut | None = Field(
        default=None,
        description="Set while GAIA makes the calls they said yes to, when there are several",
    )
    completed_at: datetime | None = None
    closes_at: datetime | None = Field(
        default=None,
        description="When GAIA closes it because nobody touches it, unless somebody does; null otherwise",
    )
    is_tidied: bool = Field(
        default=False, description="GAIA closed it because nobody touched it any more"
    )
    created_at: datetime


class TaskTidyRequest(BaseModel):
    """What to do with tasks GAIA asked about because nobody touches them."""

    model_config = ConfigDict(extra="forbid")

    task_ids: list[str] = Field(min_length=1, max_length=TASK_OPEN_MAX)
    is_kept: bool


class LinkAsksResponse(ResponseModel):
    """What waits for the user, for whoever opened it from a message."""

    tasks: list[TaskResponse]


class TaskListResponse(ResponseModel):
    """The page's tasks, open first, and whether any were left out."""

    tasks: list[TaskResponse]
    has_more: bool
    usage_back_at: datetime | None = Field(
        default=None,
        description="When GAIA goes on, while its tasks wait because the user's AI usage is used up",
    )


class TaskDetailResponse(TaskResponse):
    """A task opened in the panel."""

    body: str | None = None
    checklist: list[ChecklistItem]
    subtasks: list[TaskResponse]
    related: list[TaskLink]
    notes: list[TaskNote]
    suggestion: str | None = None
    reads_only_from_apps: bool
    origin: TaskOrigin | None = None
    source_url: str | None = Field(default=None, description="The email thread it is about")
    conversation_id: str | None = Field(
        default=None, description="The chat its runs happen in; null before the first one"
    )
    last_answer: LastAnswer | None = Field(
        default=None,
        description="What they last answered it, whatever that was for; null once taken back",
    )
    is_published: bool = Field(description="Whether a copy of it is on Explore")
    is_inbox: bool = Field(description="It is the Inbox desk, which shows the rest of the mail")


class TaskConversationResponse(ResponseModel):
    """The chat about a task."""

    conversation_id: str


class WebhookAckResponse(ResponseModel):
    """The answer to a call of a task's link."""

    accepted: bool = Field(description="False when this delivery came before, or the task is off")


class TaskRunCall(ResponseModel):
    """One thing a run did."""

    app: str | None = None
    label: str = Field(description="What it was, in words: 'Searching the web'")
    failed: bool


class TaskRunResponse(ResponseModel):
    """One run of a task."""

    id: str
    cause: RunCause
    status: str
    end_reason: RunEndReason | None = None
    started_at: datetime
    completed_at: datetime | None = None
    duration_seconds: float | None = None
    summary: str | None = Field(
        default=None,
        description="What came of it; of one that didn't work, why, when that is known",
    )
    calls: list[TaskRunCall]
    conversation_id: str | None = None


class TaskRunListResponse(ResponseModel):
    """A page of runs, newest first; send next_before back for the older ones."""

    runs: list[TaskRunResponse]
    next_before: datetime | None = None
