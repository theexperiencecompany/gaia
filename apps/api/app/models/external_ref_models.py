"""The outside object a task is about: a mail thread, an inbox, or the user's apps."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class ExternalRefSource(StrEnum):
    """The kind of outside object a task is about."""

    GMAIL_THREAD = "gmail_thread"
    # A mailbox the Inbox desk triages, keyed by its integration id.
    INBOX_DESK = "inbox_desk"
    # A question many people mailed the user, keyed by its words: one answer goes to all of them.
    MAIL_QUESTION = "mail_question"
    # The one task that learns the user from their connected apps, keyed by APP_LEARNER_REF_ID.
    APP_LEARNER = "app_learner"

    @property
    def stands_open(self) -> bool:
        """Whether this kind's task is never finished, so the brief never lists it as work in progress."""
        return self in (ExternalRefSource.INBOX_DESK, ExternalRefSource.APP_LEARNER)


class ExternalRef(BaseModel):
    """The outside object a task is about; at most one open task per user holds a given ref."""

    model_config = ConfigDict(frozen=True)

    source: ExternalRefSource
    id: str = Field(min_length=1)
    # The connected account the object lives in: a Gmail thread id means nothing outside its mailbox.
    account: str | None = None
