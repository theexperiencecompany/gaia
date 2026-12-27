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
    #: Only GAIA's own chat answers it; the push that carries the message opens it.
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


class WatchFired(WireModel):
    """Something a task watches for happened, and the task only tells of it."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["watch_fired"] = "watch_fired"
    task: str


class MemorySource(StrEnum):
    """Where a batch of memories was read from."""

    INBOX = "inbox"
    PAST_CONVERSATIONS = "past_conversations"


class MemoriesAdded(WireModel):
    """GAIA saved a batch of memories about the user."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["memories_added"] = "memories_added"
    learned_from: MemorySource
    #: The user's holo card was built from the same reading.
    holo_card_ready: bool = False


class TasksSetUp(WireModel):
    """GAIA set up tasks for the user after they connected an app."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["tasks_set_up"] = "tasks_set_up"
    integration: str
    #: Each task's title.
    tasks: tuple[str, ...] = Field(min_length=1)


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
    #: The tasks paused until they reconnect.
    paused_tasks: tuple[str, ...] = ()


class AllowanceState(StrEnum):
    """Where the user stands against this month's usage allowance."""

    #: Most of it is used.
    NEARLY_USED = "nearly_used"
    #: It is used up, so tasks wait for the reset.
    TASKS_PAUSED = "tasks_paused"


class AllowanceNotice(WireModel):
    """The user's monthly usage allowance is nearly or fully used."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["allowance"] = "allowance"
    state: AllowanceState
    #: When it resets, as the user reads a date.
    resets_on: str
    #: What pauses when it runs out.
    pauses: tuple[str, ...] = ("chat", "tasks")


class TasksTidied(WireModel):
    """Tasks nobody touches: those GAIA asks about, and those it asked about before and now closed."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["tasks_tidied"] = "tasks_tidied"
    #: The first few by name, and how many there are.
    asked: tuple[str, ...] = ()
    asked_count: int = 0
    closed: tuple[str, ...] = ()
    closed_count: int = 0


class HeldResults(WireModel):
    """Results the user's tasks held for the brief, now sent at once instead."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["held_results"] = "held_results"
    #: Each result as "<where it came from>: <the result as GAIA wrote it>".
    results: tuple[str, ...]


class BriefFailed(WireModel):
    """A brief failed every try, so the user gets none today."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["brief_failed"] = "brief_failed"


class RunAfter(StrEnum):
    """What happens to the run next."""

    #: It runs again at its next scheduled time.
    NEXT_OCCURRENCE = "next_occurrence"
    #: It stays stopped until the user looks at it.
    STOPPED = "stopped"


class RunNotDone(WireModel):
    """A task's run that failed every try it had, and what happens next."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["run_not_done"] = "run_not_done"
    title: str
    after: RunAfter
    #: How many tries it had.
    attempts: int
    #: Why the last one did not work, as a sentence; None when nobody knows.
    why: str | None = None


class AskedAgain(WireModel):
    """Something a task asks that the user wanted to hear again now."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["asked_again"] = "asked_again"
    task: str
    #: What came up and what is asked, in the words its page shows.
    asks: str


TellFact = Annotated[
    ApprovalAsk
    | QuestionAsk
    | BrowserAsk
    | WatchFired
    | MemoriesAdded
    | TasksSetUp
    | AccountSignedOut
    | AllowanceNotice
    | HeldResults
    | TasksTidied
    | BriefFailed
    | RunNotDone
    | AskedAgain,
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
    #: The task whose ask is all it says, so its answers go under it as buttons.
    asks_for_task: str | None = None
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
