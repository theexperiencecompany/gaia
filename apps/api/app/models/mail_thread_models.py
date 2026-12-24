"""A followed mail thread: what GAIA keeps about it, and what the model decides about it."""

from datetime import date
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class SavedDraft(BaseModel):
    """What GAIA drafted for a thread: a reply on it, or a new mail to somebody it sent the user on to."""

    model_config = ConfigDict(frozen=True)

    draft_id: str
    #: The draft's message as GAIA left it; another id on the thread means someone edited it.
    draft_message_id: str
    #: The message it answers.
    draft_for: str
    #: The thread a new mail opens; None for a reply.
    draft_thread_id: str | None = None


class MailThread(BaseModel):
    """Where a thread's task stands with its thread; each *_for names the message a thing was done for."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    last_message_id: str
    draft: SavedDraft | None = None
    nudged_for: str | None = None
    asked_for: str | None = None


class ThreadState(StrEnum):
    """What a thread asks for, as the model reads it."""

    NEEDS_REPLY = "needs_reply"
    WAITING_FOR_REPLY = "waiting_for_reply"
    ACTION_NEEDED = "action_needed"
    DONE = "done"


class DraftChange(StrEnum):
    """What becomes of the reply draft."""

    #: Leave it as it is, or have none.
    KEEP = "keep"
    WRITE = "write"
    REMOVE = "remove"


class ReplyNeeds(StrEnum):
    """What a reply that is owed still lacks from the user."""

    NOTHING = "nothing"
    #: They asked for it themselves, and the other side only wants it confirmed.
    THEIR_YES = "their_yes"
    THEIR_ANSWER = "their_answer"


class MailDecision(BaseModel):
    """One look at a thread: where it stands, its draft, and what the user is told or asked."""

    model_config = ConfigDict(extra="forbid")

    state: ThreadState
    act_by: date | None = Field(
        description="needs_reply and action_needed: the last day to act, when one is named"
    )
    known: str = Field(
        description="needs_reply: the answer as far as the facts give it, worked out; empty otherwise"
    )
    reply_needs: ReplyNeeds = Field(
        description="What a needs_reply thread's reply still lacks; nothing in any other state"
    )
    draft: DraftChange
    write_to: str = Field(
        description="The address the draft goes to when this thread sends the user on to somebody "
        "who is not on it; empty for a reply"
    )
    draft_text: str = Field(description="The whole mail when draft is write; empty otherwise")
    announced_but_missing: str = Field(
        description="What your own draft_text says is in it or with it and is not, like a file or a "
        "list; empty when it holds all it announces, or draft is not write"
    )
    question: str = Field(
        description="The one thing only the user can answer, as a question to them; empty when none"
    )
    tell_now: bool
    message: str = Field(description="What to tell the user when tell_now; empty otherwise")
    waiting_for: str = Field(
        description='What this waits for, as the user would say it, like "Priya to confirm Thursday"'
    )
    now_true: str = Field(description="Where the thread stands, at most 60 words")
    log: str = Field(description="One line on what is new since the last look")
    work: str = Field(
        description="Work beyond reading and writing this mail that GAIA should do now; empty when none"
    )
