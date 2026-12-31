"""The conversation log: its entries, the state folded from them, and the step's decision types."""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, Field, JsonValue, model_validator

from app.constants.chat import ConversationSource
from app.constants.notifications import ProactiveMessageClass
from app.constants.waits import WaitCondition
from app.models.chat_models import ReactionBy
from app.models.hil_models import ApprovalDescription
from app.models.message_models import FileData, SelectedCalendarEventData, SelectedWorkflowData
from app.models.todo_wake_models import TodoRunWake
from app.models.workflow_models import TriggerType
from app.models.workflow_trigger_models import WorkflowTriggerContext
from app.utils.timezone import ValidTimezone
from shared.py.analytics.catalog.attribution import Attribution
from shared.py.analytics.catalog.properties import Identifier
from shared.py.approvals import ActionResult, ApprovalDecider, ApprovalOutcome
from shared.py.conversation_wire import (
    WIRE_CONFIG,
    FailureReason,
    ImageData,
    ReplyOutcome,
    ReplyToMessageData,
    ToolDataEntry,
)


class EntryKind(StrEnum):
    """Discriminator of a conversation log entry."""

    USER_MESSAGE = "user_message"
    STOP_REQUESTED = "stop_requested"
    BARGE_IN = "barge_in"
    WORKFLOW_FIRED = "workflow_fired"
    TODO_WOKE = "todo_woke"
    NOTICE = "notice"
    WORK_STARTED = "work_started"
    APPROVAL_REQUESTED = "approval_requested"
    APPROVAL_DECIDED = "approval_decided"
    WORK_FINISHED = "work_finished"
    REPLY = "reply"
    REPLY_SETTLED = "reply_settled"
    WAIT_MET = "wait_met"


#: The kinds whose append advances a conversation's sync clock: each adds or ends a row a client shows.
SYNCED_KINDS: frozenset[str] = frozenset(
    {
        EntryKind.USER_MESSAGE,
        EntryKind.REPLY,
        EntryKind.REPLY_SETTLED,
        EntryKind.NOTICE,
        EntryKind.TODO_WOKE,
        EntryKind.WORKFLOW_FIRED,
        EntryKind.WORK_STARTED,
        EntryKind.WORK_FINISHED,
    }
)
#: The kinds whose text search reads and a pin marks.
TEXT_KINDS: frozenset[str] = frozenset({EntryKind.USER_MESSAGE, EntryKind.REPLY, EntryKind.NOTICE})
PINNABLE_KINDS: frozenset[str] = frozenset({EntryKind.USER_MESSAGE, EntryKind.REPLY})


class StopBy(StrEnum):
    """Who asked for a Stop: the user's button or command, or GAIA's cancel_executor tool."""

    USER = "user"
    GAIA = "gaia"


class WorkOutcome(StrEnum):
    """How a piece of background work ended."""

    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"
    LOST = "lost"


class Reaction(BaseModel):
    """An emoji on a user message; a field updated in place, never a state change."""

    model_config = WIRE_CONFIG

    emoji: str = Field(min_length=1)
    by: ReactionBy


class _Entry(BaseModel):
    model_config = WIRE_CONFIG

    id: str = Field(min_length=1, description="Producer-minted idempotency key")


class UserMessage(_Entry):
    """A message the user sent from any surface."""

    kind: Literal[EntryKind.USER_MESSAGE] = EntryKind.USER_MESSAGE
    text: str
    surface: ConversationSource
    platform_message_id: str | None = None
    reply_to: str | None = None
    retry_of: str | None = None
    file_ids: tuple[str, ...] = ()
    # The attached files as stored when the message was accepted, so every device shows them.
    files: tuple[FileData, ...] = ()
    # What reframes the turn, as a chat send carried it: a pinned tool, a workflow to run,
    # a calendar event, the message replied to.
    selected_tool: Identifier | None = None
    tool_category: Identifier | None = None
    selected_workflow: SelectedWorkflowData | None = None
    selected_calendar_event: SelectedCalendarEventData | None = None
    reply_to_message: ReplyToMessageData | None = None
    reaction: Reaction | None = None
    # The browser's PostHog session the message was sent from: what it causes is counted there.
    posthog_session_id: Identifier | None = None
    # Sent at account linking and answered there by the bot's introduction: it wakes no step.
    first_contact: bool = False
    pinned: bool = False
    # Shown on a todo run's wake message written before TodoWoke existed.
    todo_run_wake: TodoRunWake | None = None
    # History the entries migration rewrote: already answered, it wakes no step.
    imported: bool = False
    # Bumped on each in-place update; a client applies an update only when it is newer.
    revision: int = Field(default=0, ge=0)


class StopRequested(_Entry):
    """A Stop: cancels every input and piece of work caused at or before covers_through."""

    kind: Literal[EntryKind.STOP_REQUESTED] = EntryKind.STOP_REQUESTED
    by: StopBy
    # None covers everything before this entry.
    covers_through: int | None = Field(default=None, ge=0)


class BargeIn(_Entry):
    """The user spoke over a voice reply, having heard its text only up to heard_through characters."""

    kind: Literal[EntryKind.BARGE_IN] = EntryKind.BARGE_IN
    reply_id: str
    heard_through: int = Field(ge=0)


class WorkflowRun(BaseModel):
    """What a workflow's turn runs: the workflow, the trigger that fired it, and the fire's bookkeeping."""

    model_config = WIRE_CONFIG

    workflow: SelectedWorkflowData
    # The execution record this run closes; its tool calls are recorded under this id.
    execution_id: str = Field(min_length=1)
    # The zone the run's clock reads, resolved by the fire.
    timezone: ValidTimezone
    trigger: WorkflowTriggerContext
    # Who fired it, so the run that answers the fire is attributed to its schedule, trigger or user.
    attribution: Attribution
    # The browser session a user's own run came from; absent for a schedule or a trigger.
    posthog_session_id: Identifier | None = None


class WorkflowFired(_Entry):
    """A workflow fired into this conversation; it is answered on its own, never merged."""

    kind: Literal[EntryKind.WORKFLOW_FIRED] = EntryKind.WORKFLOW_FIRED
    run: WorkflowRun
    # Answered by its playbook replay, whose work it causes: it wakes no step.
    replayed: bool = False


class TodoReportForm(StrEnum):
    """The report form a run logged before every report became a write-up; read from old entries only."""

    WRITE_UP = "write_up"
    AS_WRITTEN = "as_written"


class TodoRun(BaseModel):
    """One run of a tracked todo: the todo, the run and what woke it."""

    model_config = WIRE_CONFIG

    todo_id: str = Field(min_length=1)
    # The run's own id: its finish entry and its durable finish job are keyed by it.
    run_id: str = Field(min_length=1)
    title: str
    trigger_type: TriggerType
    # Read when the run starts: a run that completes its todo tears its watches down.
    runs_once: bool
    wake: TodoRunWake
    attribution: Attribution
    # URGENT when an event the trigger gate let through quiet hours woke the run.
    message_class: ProactiveMessageClass = ProactiveMessageClass.ROUTINE


class TodoWoke(_Entry):
    """A tracked todo's run woke; the work it starts answers it, and so does the reply that reports that work."""

    kind: Literal[EntryKind.TODO_WOKE] = EntryKind.TODO_WOKE
    run: TodoRun


class NoticeLink(BaseModel):
    """A link a notice carries as a button: a chat app's inline button, or the bare URL where it has none."""

    model_config = WIRE_CONFIG

    label: str = Field(min_length=1)
    url: str = Field(min_length=1)


class Notice(_Entry):
    """Text delivered to the user outside a step, with the cards of the work it reports."""

    kind: Literal[EntryKind.NOTICE] = EntryKind.NOTICE
    text: str
    origin: str
    tool_data: tuple[ToolDataEntry, ...] = ()
    follow_up_actions: tuple[str, ...] = ()
    # A hosted image a chat platform shows as a photo, captioned with the first bubble.
    image_url: str | None = None
    # Shown as buttons under the text, never written into it.
    links: tuple[NoticeLink, ...] = ()


def work_entry_id(task_id: str) -> str:
    """Return the id a task's WorkStarted is logged under."""
    return f"work:{task_id}"


class WorkStarted(_Entry):
    """Background work dispatched for the inputs through cause_through."""

    kind: Literal[EntryKind.WORK_STARTED] = EntryKind.WORK_STARTED
    task_id: str
    # 0: carried work started in an empty conversation, caused by nothing logged before it.
    cause_through: int = Field(ge=0)
    # The oldest seq of the inputs it answers, where its reply's quote looks from; 1 on older work.
    cause_from: int = Field(default=1, ge=0)
    answers: tuple[str, ...] = ()
    # The live task this one was handed to while it ran; the two finish, and stop, as one.
    joins: str | None = None
    # Ended work this run carries on: the decision on an approval it asked for woke it. The two
    # show as one work item; each finishes on its own.
    continues: str | None = None
    # A background subagent or browser job: its result lands in another run, so its finish wakes nothing.
    detached: bool = False
    # A workflow's playbook replay: it runs alone, so it never starts beside other work or a fire, nor they beside it.
    exclusive: bool = False
    # The tool call id of the comms hand-off card that started it; the work's bubble carries that card.
    handoff: str | None = None


class ApprovalRequested(_Entry):
    """Live work paused on the user's approval: everything its card shows."""

    kind: Literal[EntryKind.APPROVAL_REQUESTED] = EntryKind.APPROVAL_REQUESTED
    task_id: str
    approval_id: str
    # The gated call in plain words; its headline is the one line a list shows.
    description: ApprovalDescription
    # When the request lapses (None: it never does).
    expires_at: AwareDatetime | None = None
    tool_call_id: str = ""
    gated_tool_name: str = ""
    integration_name: str | None = None
    # The gated call's own arguments, as the model wrote them.
    args_preview: dict[str, JsonValue] = Field(default_factory=dict)
    # Why auto mode did not cover the call, in the intent judge's words.
    auto_reason: str | None = None
    # The call asks in every mode, so no client offers "always allow" on it.
    always_asks: bool = False
    # Its number among the approvals open with it, given by the log as it appends the request and kept
    # while it is open, so "yes 2" means the same approval to every surface; None on a request logged before.
    number: int | None = Field(default=None, ge=1)


class ApprovalDecided(_Entry):
    """A pending approval ended; decider names who approved or denied it (None when nobody did).

    An approved action's end is logged as the same decision restated with action set; the latest
    one for an approval is its card's state.
    """

    kind: Literal[EntryKind.APPROVAL_DECIDED] = EntryKind.APPROVAL_DECIDED
    approval_id: str
    outcome: ApprovalOutcome
    decider: ApprovalDecider | None = None
    action: ActionResult | None = None
    # The note a denial carries back to the agent.
    feedback: str | None = None


class MadeInApp(BaseModel):
    """One write a work's run made in a connected app: what its call sent and what the app gave back."""

    tool: str
    # The call's own arguments, as the model wrote them.
    arguments: dict[str, JsonValue]
    # The ids and links the app's result held, keyed by where they sat in it.
    returned: dict[str, str] = Field(default_factory=dict)


class WorkFinished(_Entry):
    """Background work ended."""

    kind: Literal[EntryKind.WORK_FINISHED] = EntryKind.WORK_FINISHED
    task_id: str
    outcome: WorkOutcome
    report: str
    # What the run made in the user's apps, read from its own calls rather than its report.
    made: tuple[MadeInApp, ...] = ()
    # The cards the work showed; they stay in the work's bubble, which the narrating reply names.
    tool_data: tuple[ToolDataEntry, ...] = ()
    # What the review of the run's declared outcome adds for the reply; not part of the report.
    note: str = ""
    # The run's own word that its report holds nothing for the user.
    nothing_for_user: bool = False
    # The image the work generated, shown in the work's bubble.
    image: ImageData | None = None
    # A chat run that left its proposals to the user: the decision starts the work that carries
    # them out, so while one waits this work is not finished. Todo and workflow runs report instead.
    continued_by_decision: bool = False
    # The run ended waiting on the user's answer to its question (ask_user).
    awaits_decision: bool = False
    # The ask is a card the user sees in the chat, so a reply saying it again only repeats the card.
    asked_by_card: bool = False
    # Cancelled with its process going down, not by a Stop.
    interrupted: bool = False
    # Read only: an entry logged before ask_user, whose run ended blocked on the user.
    blocked: bool = False

    @property
    def left_to_decision(self) -> bool:
        """Return whether the run ended leaving its proposals to the user, so its approvals still wait."""
        return self.continued_by_decision and self.outcome is WorkOutcome.DONE

    @property
    def shown_to_model(self) -> bool:
        """Return whether the result says anything: stopped work, and work that delivered its own result, do not."""
        if self.outcome is WorkOutcome.CANCELLED:
            return False
        return bool(self.report or self.note) or not self.nothing_for_user


class WaitMet(_Entry):
    """The user did what this conversation's work was waiting on; it wakes the step like a message."""

    kind: Literal[EntryKind.WAIT_MET] = EntryKind.WAIT_MET
    condition: WaitCondition
    subject_name: str
    asked_at: AwareDatetime


class Reply(_Entry):
    """GAIA's reply, appended when the user first sees it; its content is filled in place."""

    kind: Literal[EntryKind.REPLY] = EntryKind.REPLY
    reply_id: str
    attempt_id: str
    text: str = ""
    tool_data: tuple[ToolDataEntry, ...] = ()
    follow_up_actions: tuple[str, ...] = ()
    # A generated image the reply shows, as history the entries migration rewrote stored it.
    image: ImageData | None = None
    # The upload ids an old bot message carried, as history the entries migration rewrote stored them.
    file_ids: tuple[str, ...] = ()
    # The user message the reply quotes, known when it opens so a first bubble can quote it.
    quote_target: str | None = None
    # The tasks whose finished work this reply narrates; their cards stay in the work's own bubble.
    narrates: tuple[str, ...] = ()
    # Characters of the reply the user heard before a voice barge-in.
    heard_through: int | None = Field(default=None, ge=0)
    pinned: bool = False
    # History the entries migration rewrote: no attempt wrote it, so it opens nothing.
    imported: bool = False
    # Bumped on each in-place fill; a client applies an update only when it is newer.
    revision: int = Field(default=0, ge=0)

    @property
    def run_id(self) -> str:
        """Return the attempt that wrote it; each later reply of one attempt adds a number to the attempt's id."""
        return self.attempt_id.partition("/")[0]


_MAY_ANSWER_NOTHING = frozenset({ReplyOutcome.STOPPED, ReplyOutcome.FAILED, ReplyOutcome.INTERIM})


class ReplySettled(_Entry):
    """The open reply's attempt ended; through is the newest seq it answered."""

    kind: Literal[EntryKind.REPLY_SETTLED] = EntryKind.REPLY_SETTLED
    reply_id: str
    outcome: ReplyOutcome
    answers: tuple[str, ...]
    # A recovered reply fails through the old settled_through, which is 0 before any reply.
    through: int = Field(ge=0)
    # The user message this reply visibly points at; None when it sits directly under what it answers.
    quote_target: str | None
    # Set exactly when outcome is FAILED.
    failure: FailureReason | None = None
    # Every task the settled reply narrates, including work absorbed after it opened.
    narrates: tuple[str, ...] = ()
    # Settles an imported Reply, which never opened; old history may hold a reply to nothing.
    imported: bool = False
    # The seqs of the inputs this reply answered, as its closures named them; None on a settle
    # written before, which settles every input through.
    answered_seqs: tuple[int, ...] | None = None
    # The files the replying model attached; the reply sends exactly these. None on a settle
    # written before attaching existed, which sent every file its work wrote.
    attached: tuple[str, ...] | None = None

    @model_validator(mode="after")
    def _answers_unless_cut_short(self) -> "ReplySettled":
        if (self.failure is None) is (self.outcome is ReplyOutcome.FAILED):
            raise ValueError("a failed reply names its failure, and only a failed one does")
        if not self.answers and self.outcome not in _MAY_ANSWER_NOTHING and not self.imported:
            raise ValueError(f"a {self.outcome} reply answers at least one entry")
        return self


Entry = Annotated[
    UserMessage
    | StopRequested
    | BargeIn
    | WorkflowFired
    | TodoWoke
    | Notice
    | WorkStarted
    | ApprovalRequested
    | ApprovalDecided
    | WorkFinished
    | Reply
    | ReplySettled
    | WaitMet,
    Field(discriminator="kind"),
]

WakingEntry = UserMessage | WorkflowFired | WorkFinished | WaitMet


class LoggedEntry(BaseModel):
    """An entry at its position in the conversation's order."""

    model_config = WIRE_CONFIG

    seq: int = Field(ge=1)
    at: AwareDatetime
    entry: Entry


class ScreenWindow(BaseModel):
    """The entries a screen at the log's head projects from, in seq order, and where its own run of them starts.

    Entries below start are only what the run's items read beside them: none of their items is
    the window's to show.
    """

    entries: list[LoggedEntry]
    start: int = Field(ge=1)


class CommsPhase(StrEnum):
    """What the comms model is doing."""

    IDLE = "idle"
    THINKING = "thinking"
    ANSWERING = "answering"


class DisplayState(StrEnum):
    """The one status a client shows for a conversation."""

    IDLE = "idle"
    THINKING = "thinking"
    WORKING = "working"
    AWAITING_APPROVAL = "awaiting_approval"


class LiveWork(BaseModel):
    """Background work that has started and not finished or been stopped."""

    model_config = WIRE_CONFIG

    task_id: str
    cause_through: int
    cause_from: int = Field(default=1, ge=0)
    answers: tuple[str, ...]
    # In the order they were asked: with work in start order, the order a reply numbers them.
    pending_approvals: tuple[str, ...]
    # Tasks handed to this work while it ran (WorkStarted.joins); a Stop that ends it ends them.
    joined: tuple[str, ...] = ()
    detached: bool = False
    exclusive: bool = False
    # Its run ended while it waited on an approval: the decision continues it, never a narration.
    ended: bool = False
    # Approvals it asked that a decision the decision path carries on has already answered.
    decided_approvals: tuple[str, ...] = ()
    # A later work continues it (WorkStarted.continues) while it still runs: that work reports.
    taken_over: bool = False


class FinishedWork(BaseModel):
    """A finished task's waking result and the user messages that caused it, until a reply answers it."""

    model_config = WIRE_CONFIG

    seq: int = Field(ge=1)
    task_id: str
    cause_through: int
    cause_from: int = Field(default=1, ge=0)
    answers: tuple[str, ...]
    # Approvals the work asked that the user answered before its result reached them.
    decided_approvals: tuple[str, ...] = ()


# Fields a stored state may still carry from before their removal (extra keys are forbidden).
_RETIRED_STATE_FIELDS = frozenset({"amended_approvals"})


class ConversationState(BaseModel):
    """The fold of a conversation's log; only reduce changes it."""

    model_config = WIRE_CONFIG

    head: int = Field(ge=0)
    settled_through: int = Field(ge=0)
    stopped_through: int = Field(ge=0)
    # Seqs of waking entries no reply has answered yet, ascending.
    unsettled_waking: tuple[int, ...]
    comms: CommsPhase
    # The reply whose attempt has not settled yet: set by its Reply, cleared by its ReplySettled.
    open_reply: str | None
    # The seq the open reply sits at: it may answer only inputs logged below it.
    open_reply_seq: int | None = None
    work: tuple[LiveWork, ...]
    # One per WorkFinished seq in unsettled_waking.
    finished_work: tuple[FinishedWork, ...] = ()
    # Seqs of WorkflowFired entries in unsettled_waking: a fire while one is here is refused.
    unsettled_fires: tuple[int, ...] = ()
    # How many approvals were asked since none was open: the next request takes the number after it.
    approvals_asked: int = Field(default=0, ge=0)

    @model_validator(mode="before")
    @classmethod
    def _drop_retired_fields(cls, value: object) -> object:
        """Read a state stored before a field was retired: its key is dropped, the next write omits it."""
        if isinstance(value, dict):
            return {key: item for key, item in value.items() if key not in _RETIRED_STATE_FIELDS}
        return value

    @property
    def owed_answers(self) -> frozenset[str]:
        """Return the ids of the inputs whose work, running or finished, no reply has answered yet."""
        running = (entry_id for work in self.work for entry_id in work.answers)
        finished = (entry_id for work in self.finished_work for entry_id in work.answers)
        return frozenset((*running, *finished))

    @property
    def display(self) -> DisplayState:
        """Return the status to show: comms first, then approvals, then work.

        An input waiting for its step is already GAIA's to answer, so it shows as thinking.
        """
        if self.comms is not CommsPhase.IDLE or self.unsettled_waking:
            return DisplayState.THINKING
        if any(item.pending_approvals for item in self.work):
            return DisplayState.AWAITING_APPROVAL
        return DisplayState.WORKING if self.work else DisplayState.IDLE

    @property
    def going_since(self) -> int | None:
        """Return the seq of the entry behind the oldest thing not finished here, None when the conversation is idle."""
        finished = {work.seq for work in self.finished_work}
        causes = [work.cause_from for work in (*self.work, *self.finished_work)]
        waiting = [seq for seq in self.unsettled_waking if seq not in finished]
        oldest = min((*causes, *waiting), default=None)
        # Work started in an empty log is caused from 0, and is itself the first entry.
        return None if oldest is None else max(oldest, 1)

    @property
    def asking(self) -> tuple[str, ...]:
        """Return the pending approvals in the one order every surface numbers them: the screen's."""
        return tuple(approval for item in self.work for approval in item.pending_approvals)


class KickStep(BaseModel):
    """Run advance for this conversation."""

    model_config = WIRE_CONFIG


class Preempt(BaseModel):
    """Raise the running step's preempt hint."""

    model_config = WIRE_CONFIG

    stop_through: int | None = None
    barge_reply_id: str | None = None


class CancelWork(BaseModel):
    """Cancel exactly these tasks, and close the approvals they wait on."""

    model_config = WIRE_CONFIG

    task_ids: tuple[str, ...] = Field(min_length=1)
    approval_ids: tuple[str, ...] = ()
    # Who asked for the Stop this cancel carries out; None for one logged before it was kept.
    by: StopBy | None = None


class StopBrowser(BaseModel):
    """Release the conversation's browser if it waits between runs: a Stop covering no work still stops it."""

    model_config = WIRE_CONFIG


class WithdrawApprovals(BaseModel):
    """Close the approvals a run left waiting when it ended: nothing can carry out a decision on them now."""

    model_config = WIRE_CONFIG

    approval_ids: tuple[str, ...] = Field(min_length=1)


class StartAck(BaseModel):
    """React to a user message the moment it is accepted."""

    model_config = WIRE_CONFIG

    message_id: str


Effect = KickStep | Preempt | CancelWork | StopBrowser | WithdrawApprovals | StartAck


class Transition(BaseModel):
    """An accepted entry's next state and the effects the append must run."""

    model_config = WIRE_CONFIG

    state: ConversationState
    effects: tuple[Effect, ...]


class RejectReason(StrEnum):
    """Why reduce refused an entry; a rejected entry is never appended."""

    OUT_OF_ORDER = "out_of_order"
    STOP_COVERS_FUTURE = "stop_covers_future"
    CAUSE_STOPPED = "cause_stopped"
    CAUSE_NOT_BEFORE_WORK = "cause_not_before_work"
    TASK_ALREADY_LIVE = "task_already_live"
    TASK_NOT_LIVE = "task_not_live"
    REPLY_ALREADY_OPEN = "reply_already_open"
    REPLY_NOT_OPEN = "reply_not_open"
    REPLY_ANSWERS_FUTURE = "reply_answers_future"
    REPLY_ABOVE_ITS_INPUT = "reply_above_its_input"
    SHOWN_TEXT_TAKEN_BACK = "shown_text_taken_back"
    FIRE_OVERLAPS = "fire_overlaps"


class Rejected(BaseModel):
    """An entry reduce refused."""

    model_config = WIRE_CONFIG

    reason: RejectReason


class CommitReason(StrEnum):
    """What committed a comms attempt."""

    VISIBLE_TEXT = "visible_text"
    MODEL_OUTPUT = "model_output"
    REACTION = "reaction"


class Verdict(StrEnum):
    """What a running comms attempt does next."""

    CONTINUE = "continue"
    RESTART = "restart"
    STOP = "stop"
    TRUNCATE = "truncate"
    LOST = "lost"


class MergeGroup(StrEnum):
    """Waking inputs merge into one attempt only within a group."""

    INTERACTIVE = "interactive"
    BACKGROUND = "background"


class Batch(BaseModel):
    """The waking entries one comms attempt was given, seqs start through end."""

    model_config = WIRE_CONFIG

    start: int = Field(ge=1)
    end: int = Field(ge=1)
    waking: tuple[LoggedEntry, ...]
    first_at: AwareDatetime
    #: What the batch's plain yes or no already decided, told to each of its runs.
    decided: str | None = None


class PreemptHint(BaseModel):
    """The advisory head a running step races its model call against."""

    model_config = WIRE_CONFIG

    head: int = Field(ge=0)
    stop_through: int = Field(ge=0)
    barge_reply_id: str | None = None
    epoch: int


class VisibleEntry(BaseModel):
    """An entry the user can see in the conversation: a user message or a reply."""

    model_config = WIRE_CONFIG

    seq: int = Field(ge=1)
    id: str
    is_user_message: bool
    # For a reply: the inputs its settle answered; empty while it is still open.
    answers: tuple[str, ...] = ()


class StepClaim(BaseModel):
    """A step's exclusive claim on a conversation, fenced by epoch."""

    model_config = WIRE_CONFIG

    conversation_id: str
    user_id: str
    epoch: int
    # The step was taken from a holder that died, so what it appended may never have been published.
    took_over: bool = False
