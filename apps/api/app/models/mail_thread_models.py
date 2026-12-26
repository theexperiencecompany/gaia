"""A followed mail thread: what GAIA keeps about it, and what the model decides about it."""

from datetime import date, datetime, time
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from app.constants.mail_groups import ReplyKind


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

    @property
    def is_new_mail(self) -> bool:
        """Whether it goes to somebody the thread sent the user on to, and answers nobody on it."""
        return self.draft_thread_id is not None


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


class TimeFit(StrEnum):
    """How a time somebody offers sits with the user."""

    #: Inside a time their calendar leaves free.
    FREE = "free"
    NOT_FREE = "not_free"
    #: Free or not, they do not want it, going by what they said.
    NOT_WANTED = "not_wanted"


class OfferedTime(BaseModel):
    """A time to meet that a mail offers the user."""

    model_config = ConfigDict(extra="forbid")

    day: date
    clock: str = Field(
        pattern=r"^([01]\d|2[0-3]):[0-5]\d$",
        description='When it starts on the user\'s clock, as 24 hours: a meeting "at 4" is 16:00',
    )
    fit: TimeFit

    @property
    def starts(self) -> datetime:
        """The start on the user's clock."""
        return datetime.combine(self.day, time.fromisoformat(self.clock))


class StatedFact(BaseModel):
    """Something GAIA states to the user, and the words it was read in."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(description="The fact, letter for letter as you wrote it")
    said: str = Field(description="The words it comes from, copied letter for letter")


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
    times_offered: list[OfferedTime] = Field(
        description="Each day and time to meet that their newest mail offers; empty when it offers none"
    )
    draft: DraftChange
    write_to: str = Field(
        description="The address the draft goes to when this thread sends the user on to somebody "
        "who is not on it; empty for a reply"
    )
    draft_text: str = Field(description="The whole mail when draft is write; empty otherwise")
    commits: bool = Field(
        description="Whether sending your draft binds the user: it agrees, accepts, declines, "
        "promises, books, sets a time or a price; false when it only answers, thanks or asks"
    )
    reply_kind: ReplyKind = Field(
        description="What your draft does: thanks (thanks or confirms you got it), answer (gives a "
        "fact already known), follow_up (reminds somebody who has not answered), other (anything "
        "else, and when no draft of yours waits)"
    )
    announced_but_missing: str = Field(
        description="What your own draft_text says is in it or with it and is not, like a file or a "
        "list; empty when it holds all it announces, or draft is not write"
    )
    question: str = Field(
        description="The one thing only the user can answer, as a question to them; empty when none"
    )
    choices: list[str] = Field(
        description="The 2 to 4 answers question can have, a few words each, when picking one "
        "answers it; empty otherwise"
    )
    happened: str = Field(
        description="What happened, as one plain sentence in a list; empty when nothing waits for "
        "the user"
    )
    send_question: str = Field(
        description="What sending your draft comes to, as a question of a few words; empty when no "
        "draft of yours waits"
    )
    because: str = Field(
        description="Why you wrote or ask it this way, as one short sentence; empty when that is plain"
    )
    their_words: str = Field(
        description="The few words of their newest mail that ask for it, copied letter for letter; "
        "empty when nothing waits for the user"
    )
    facts: list[StatedFact] = Field(
        description="Where the numbers, days and names in happened, because, the questions and "
        "draft_text come from"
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
