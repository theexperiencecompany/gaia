"""The facts a background notice is written from: code states what happened, the AI writes every word."""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.utils.written_urls import written_urls


class NoticeKind(StrEnum):
    """What happened that the user is told about."""

    REMINDER_FIRED = "reminder_fired"
    WORKFLOW_PAUSED = "workflow_paused"


class NoticeLink(BaseModel):
    """A link the message must carry: what it opens, and where."""

    model_config = ConfigDict(frozen=True)

    label: str = Field(min_length=1)
    url: str = Field(min_length=1)


class _NoticeFacts(BaseModel):
    model_config = ConfigDict(frozen=True)

    @property
    def urls(self) -> tuple[str, ...]:
        """Return the URLs the written message has to carry unchanged."""
        return ()


class ReminderFired(_NoticeFacts):
    """A reminder the user set went off: its own words."""

    kind: Literal[NoticeKind.REMINDER_FIRED] = NoticeKind.REMINDER_FIRED
    title: str
    body: str

    @property
    def urls(self) -> tuple[str, ...]:
        """Return every URL the user put in the reminder: a meeting or a page it sends them to."""
        return tuple(dict.fromkeys(written_urls(f"{self.title}\n{self.body}")))


class WorkflowPaused(_NoticeFacts):
    """A workflow could not run because apps it needs are not connected; it waits for them."""

    kind: Literal[NoticeKind.WORKFLOW_PAUSED] = NoticeKind.WORKFLOW_PAUSED
    workflow_title: str
    missing_apps: tuple[str, ...] = Field(min_length=1)
    reconnect: NoticeLink

    @property
    def urls(self) -> tuple[str, ...]:
        """Return the reconnect link's URL."""
        return (self.reconnect.url,)


NoticeFacts = Annotated[ReminderFired | WorkflowPaused, Field(discriminator="kind")]
