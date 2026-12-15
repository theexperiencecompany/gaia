"""What code hands GAIA to tell the user: typed facts and links, never the words.

The comms voice writes the message from these (services/conversation/tell.py); the facts
cross to the model whole. Several asks in one Tell are written as one message.
"""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.constants.browser import HandoffMode
from app.constants.notifications import ProactiveMessageClass
from app.models.hil_models import ApprovalDetail
from app.models.notification.details_models import NotificationDetails
from app.models.notification.notification_models import ChannelConfig, NotificationSourceEnum
from app.models.wire_models import WireModel


class LinkPurpose(StrEnum):
    """What a link opens, so the writer can put it on the right words."""

    #: The chat in GAIA the ask waits in, where it is answered.
    ANSWER_IN_CHAT = "answer_in_chat"
    #: The live browser the user takes a step in.
    LIVE_BROWSER = "live_browser"


class TellLink(BaseModel):
    """A link the message must carry, as a link on the writer's own words."""

    model_config = ConfigDict(frozen=True)

    purpose: LinkPurpose
    url: str


class AskedWhere(StrEnum):
    """Where the user answers: the chat app they read it in, or GAIA's own chat."""

    #: A reply in the chat app the message arrives in answers it.
    REPLY_HERE = "reply_here"
    #: Only GAIA's chat (the ANSWER_IN_CHAT link) answers it.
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


TellFact = Annotated[ApprovalAsk | QuestionAsk | BrowserAsk, Field(discriminator="kind")]


class Tell(BaseModel):
    """One message GAIA writes to the user from facts, and how it is delivered.

    The id is the notification's, so a replayed producer tells once.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    user_id: str
    #: The conversation the facts come from; its recent turns are the writer's context.
    conversation_id: str
    facts: tuple[TellFact, ...] = Field(min_length=1)
    links: tuple[TellLink, ...] = ()
    source: NotificationSourceEnum
    channels: tuple[ChannelConfig, ...]
    details: NotificationDetails | None = None
    message_class: ProactiveMessageClass = ProactiveMessageClass.ROUTINE


class WrittenTell(BaseModel):
    """The message the comms voice wrote: a push title and the chat message."""

    title: str = Field(min_length=1)
    message: str = Field(min_length=1)
