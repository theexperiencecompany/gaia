"""What code hands GAIA to tell the user: typed facts and links, never the words.

The comms voice writes the message from these (services/conversation/tell.py); the facts
cross to the model whole. Several asks in one Tell are written as one message.
"""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.constants.browser import HandoffMode
from app.constants.notifications import LinkPurpose, ProactiveMessageClass
from app.models.hil_models import ApprovalDetail
from app.models.notification.details_models import NotificationDetails
from app.models.notification.notification_models import (
    ChannelConfig,
    NotificationSourceEnum,
    NotificationType,
)
from app.models.wire_models import WireModel
from shared.py.analytics.catalog.billing import LimitWindow


class TellLink(BaseModel):
    """A link the delivery layer attaches under the message as a button; the writer never sees it."""

    model_config = ConfigDict(frozen=True)

    purpose: LinkPurpose
    #: An app path (/c/...) or an absolute URL.
    url: str
    #: What the button's label names, for a purpose whose label names something (Reconnect Gmail).
    name: str | None = None


class AskedWhere(StrEnum):
    """Where the user answers: the chat app they read it in, or GAIA's own chat."""

    #: A reply in the chat app the message arrives in answers it.
    REPLY_HERE = "reply_here"
    #: Only GAIA's chat (the ANSWER_IN_CHAT button) answers it.
    IN_GAIA = "in_gaia"
    #: A group chat asked: the user answers in that group.
    IN_THE_GROUP = "in_the_group"


class ApprovalAsk(WireModel):
    """A gated action waiting on the user's yes or no."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["approval"] = "approval"
    #: The action in plain words, as the approval card titles it.
    action: str
    details: tuple[ApprovalDetail, ...] = ()
    #: On a re-ask after a yes with a change: what the change set.
    changes: tuple[ApprovalDetail, ...] = ()
    integration: str | None = None
    answered: AskedWhere


class QuestionAsk(WireModel):
    """A question GAIA's work asked and waits on."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["question"] = "question"
    #: The question in the run's own words.
    question: str
    answered: AskedWhere


class BrowserAsk(WireModel):
    """A step in the browser only the user can take."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["browser"] = "browser"
    #: The step, in the run's own words.
    step: str
    #: TAKE_OVER: done in the live browser; REPLY: answered with a reply.
    mode: HandoffMode
    #: A sign-in GAIA keeps (encrypted) for next time; the user can remove it in Browser settings.
    saves_login: bool = False
    answered: AskedWhere


class TodoState(StrEnum):
    """Why a tracked todo needs the user's look."""

    EXPIRED = "expired"
    OVERDUE = "overdue"
    #: Nothing has happened on it for a long while.
    DORMANT = "dormant"


class TodoAttention(WireModel):
    """A tracked todo that needs the user's look."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["todo_attention"] = "todo_attention"
    todo: str
    state: TodoState
    #: Days overdue, or idle.
    days: int | None = None
    #: What GAIA's check of the todo found, in its own words.
    finding: str | None = None


class WatchFired(WireModel):
    """An event a tracked todo watches happened, and its run had nothing to say about it."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["watch_fired"] = "watch_fired"
    todo: str
    event: str


class MemoriesAdded(WireModel):
    """GAIA saved a batch of memories about the user."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["memories_added"] = "memories_added"
    #: Where they came from, e.g. "your past conversations", "your inbox".
    learned_from: str
    #: The user's holo card was built from the same reading.
    holo_card_ready: bool = False


class WorkflowsSetUp(WireModel):
    """GAIA set up workflows for the user after they connected an integration."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["workflows_set_up"] = "workflows_set_up"
    integration: str
    #: Each workflow, as its title and what it does.
    workflows: tuple[str, ...]


class ExpiryCause(StrEnum):
    """Why a connected account stopped working, when the integration said."""

    REVOKED = "revoked"
    EXPIRED = "expired"


class AccountSignedOut(WireModel):
    """A connected account GAIA can no longer use until the user signs back in."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["account_signed_out"] = "account_signed_out"
    integration: str
    #: The account's name when the user has several of this integration.
    account: str | None = None
    cause: ExpiryCause | None = None
    #: The workflows paused until they reconnect.
    paused_workflows: tuple[str, ...] = ()


class WorkflowPaused(WireModel):
    """A workflow paused because apps it needs are not connected; it resumes once they are."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["workflow_paused"] = "workflow_paused"
    workflow: str
    missing_apps: tuple[str, ...]


class AllowanceState(StrEnum):
    """Where the user stands against this month's usage allowance."""

    #: Most of it is used.
    NEARLY_USED = "nearly_used"
    #: It is used up, so tracked todos wait for the reset.
    TODOS_PAUSED = "todos_paused"
    #: It is used up, so the message the user just sent was not answered.
    USED_UP = "used_up"


class AllowanceNotice(WireModel):
    """The user's monthly usage allowance is nearly or fully used."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["allowance"] = "allowance"
    state: AllowanceState
    #: When it resets, as the user reads a date.
    resets_on: str
    #: What pauses when it runs out.
    pauses: tuple[str, ...] = ("chat", "workflows", "tracked todos")


class HeldResults(WireModel):
    """Results the user's todos and workflows held for the brief, now sent at once instead."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["held_results"] = "held_results"
    #: Each result as "<where it came from>: <the result as GAIA wrote it>".
    results: tuple[str, ...]


class RunSubject(StrEnum):
    """What did not run: one of the user's workflows or one of their tracked todos."""

    WORKFLOW = "workflow"
    TRACKED_TODO = "tracked_todo"


class RunBlock(StrEnum):
    """Why a run did not happen."""

    #: It ran and failed every attempt it had.
    FAILED = "failed"
    #: Today's AI usage is used up.
    OUT_OF_DAILY_USAGE = "out_of_daily_usage"
    #: This month's AI usage allowance is used up.
    OUT_OF_MONTHLY_ALLOWANCE = "out_of_monthly_allowance"
    #: Today's workflow runs are used up.
    OUT_OF_RUNS_TODAY = "out_of_runs_today"
    #: The user's plan does not include automated runs.
    NOT_ON_PLAN = "not_on_plan"


class RunAfter(StrEnum):
    """What happens to the run next."""

    #: It runs again at its next scheduled time.
    NEXT_OCCURRENCE = "next_occurrence"
    #: It runs again once the limit resets.
    AFTER_RESET = "after_reset"
    #: It stays stopped until the user looks at it.
    STOPPED = "stopped"


class RunNotDone(WireModel):
    """A workflow or tracked todo run that did not happen, and what happens next."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["run_not_done"] = "run_not_done"
    subject: RunSubject
    title: str
    block: RunBlock
    #: What happens to it next, when that is worth saying.
    after: RunAfter | None = None
    #: How many attempts it had, for a run that failed.
    attempts: int | None = None
    #: When the limit resets, as the user reads it.
    resets: str | None = None
    #: Whether upgrading to Pro would lift the limit.
    pro_lifts_it: bool = False


class BudgetStopped(WireModel):
    """A reply GAIA stopped partway because a usage limit bound, with what it had so far."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["budget_stopped"] = "budget_stopped"
    #: Which limit bound: the day's usage, the month's allowance, or one request's size.
    window: LimitWindow
    #: When it lifts, as the user reads it; None for one task's size, which nothing resets.
    resets: str | None = None
    #: Whether upgrading to Pro would lift it.
    pro_lifts_it: bool = False
    #: The reply ended with what it had so far.
    stopped_partway: Literal[True] = True
    #: What gets past it: waiting for the reset, or a smaller request (one request's size).
    gets_past_it: Literal["wait_for_reset", "a_smaller_request"] = "wait_for_reset"


TellFact = Annotated[
    ApprovalAsk
    | QuestionAsk
    | BrowserAsk
    | TodoAttention
    | WatchFired
    | MemoriesAdded
    | WorkflowsSetUp
    | AccountSignedOut
    | WorkflowPaused
    | AllowanceNotice
    | HeldResults
    | RunNotDone
    | BudgetStopped,
    Field(discriminator="kind"),
]


class Tell(BaseModel):
    """One message GAIA writes to the user from facts, and how it is delivered.

    The id is the notification's, so a replayed producer tells once.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    user_id: str
    #: The conversation the facts come from, whose recent turns are the writer's context, and
    #: where the message lands when routing picks it; None for a fact of no conversation.
    conversation_id: str | None = None
    facts: tuple[TellFact, ...] = Field(min_length=1)
    links: tuple[TellLink, ...] = ()
    source: NotificationSourceEnum
    #: Where it goes; empty lets the notify pipeline route it (inbox, chat app, conversation, push).
    channels: tuple[ChannelConfig, ...] = ()
    details: NotificationDetails | None = None
    type: NotificationType = NotificationType.INFO
    #: 1 is highest, as the notification's.
    priority: int = Field(default=3, ge=1, le=5)
    message_class: ProactiveMessageClass = ProactiveMessageClass.ROUTINE


class WrittenTell(BaseModel):
    """The message the comms voice wrote: a push title and the chat message."""

    title: str = Field(min_length=1)
    message: str = Field(min_length=1)
