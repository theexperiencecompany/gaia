"""What a task asks of the user, in the words every surface shows: the page, a message and the brief."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, PositiveInt, model_validator

from app.constants.chat import ConversationSource
from app.constants.integrations import GMAIL_INTEGRATION_ID
from app.constants.mail_groups import ReplyKind
from app.constants.tasks import MailFate
from app.models.ask_file_models import AskFile, MadeFile
from app.models.document_models import OwnedDocument
from app.models.field_types import NonBlankStr
from app.models.hil_models import ApprovalDetail
from app.schemas.common import ResponseModel


class AskFact(ResponseModel):
    """A few words of an ask the user can check, and where GAIA read them."""

    model_config = ConfigDict(frozen=True)

    #: As they stand in the ask or its draft, so they can be found there.
    text: str
    #: The words they come from, as they were written.
    said: str
    #: Who wrote them, by name, or the calendar they stand in; None when GAIA knows them of the user.
    said_by: str | None = None
    is_own: bool = False
    said_at: datetime | None = None


class AskMail(ResponseModel):
    """What somebody wrote that an ask is about, as it came in: a mail, or a message in another app."""

    model_config = ConfigDict(frozen=True)

    #: The app it came in, by its integration id.
    app: str = GMAIL_INTEGRATION_ID

    from_name: str
    #: Where they wrote from; None outside mail, and for what was kept before it was.
    from_address: str | None = None
    #: The few words of it that ask.
    said: str
    body: str
    at: datetime | None = None


class StepBy(StrEnum):
    """Who did a step of an ask's story."""

    THEM = "them"
    YOU = "you"
    GAIA = "gaia"


class AskStep(ResponseModel):
    """One thing that led to an ask, as a line that opens to all of it."""

    model_config = ConfigDict(frozen=True)

    by: StepBy
    #: Who it was, when it was neither the user nor GAIA.
    name: str | None = None
    #: Their mail address, by which their face is found.
    address: str | None = None
    #: The app it happened in, by its integration id.
    app: str | None = None
    #: What they did, read after who: "emailed you", "said yes to 8 emails".
    did: str
    #: The few words of theirs that ask for something.
    said: str | None = None
    #: The whole of it, when there is more than the line says.
    text: str | None = None
    at: datetime | None = None
    #: Said while the question was open: what the user asked back, or GAIA's reply to it.
    is_talk: bool = False


class OptionFact(ResponseModel):
    """One thing that tells an option from the others."""

    model_config = ConfigDict(frozen=True)

    #: What it is: "Price".
    label: NonBlankStr
    value: NonBlankStr


class AskOption(ResponseModel):
    """One answer to a question, with what tells it from the others."""

    model_config = ConfigDict(frozen=True)

    name: NonBlankStr
    #: The same few facts for every option, in the same order.
    facts: list[OptionFact] = Field(default_factory=list)


class AskCost(ResponseModel):
    """What a yes pays, every amount of it read on the page it is paid on."""

    model_config = ConfigDict(frozen=True)

    #: As it is written there: "$23.40".
    total: str
    parts: list[str] = Field(default_factory=list)
    paid_with: str | None = None
    #: The most they said it may cost, as GAIA understood them; None when they said nothing of it.
    limit: str | None = None
    #: A digest of the task's words that set it without its figure (services/tasks/limits.py).
    limit_set_in: str | None = Field(default=None, exclude=True)
    #: By how much it goes past what the user said it may cost: "$3.40"; None when it does not.
    over: str | None = None


class AskAction(ResponseModel):
    """One thing GAIA does only once the user allows it."""

    model_config = ConfigDict(frozen=True)

    #: The approval a yes or a no decides.
    id: str
    #: As one line, like "Email dana@northwind.io about the renewal".
    headline: str
    #: The app it acts in, by its integration id; None for one of GAIA's own.
    app: str | None = None
    #: Who a message greets, by name; None when it greets nobody or is no message.
    name: str | None = None
    #: Who it goes to, and what it is called or about; None where the call has no such thing.
    to: str | None = None
    about: str | None = None
    details: list[ApprovalDetail] = Field(default_factory=list)
    files: list[AskFile] = Field(default_factory=list)
    #: None when it pays for nothing, or its price could not be read.
    cost: AskCost | None = None


class AskSentMail(ResponseModel):
    """One of the mails the user said yes to on a task, and what became of it."""

    model_config = ConfigDict(frozen=True)

    #: The approval that sent it.
    id: str
    #: Who it is to: by the name it greets them with, when it does, and the address.
    name: str | None
    to: str
    fate: MailFate
    #: When it went out; None when it never did.
    sent_at: datetime | None
    #: Why nobody has it, as a few words; None when it went out.
    trouble: str | None
    #: The approval in the same ask that sends it again.
    again_id: str | None = None


class LinkAnswer(StrEnum):
    """What an ask was answered with, wherever it was shown."""

    YES = "yes"
    NO = "no"
    #: Ask again later, at the time that comes with it.
    LATER = "later"
    #: Take back an answer that is still held.
    UNDO = "undo"
    #: Words for GAIA: the answer to its question, or what to change in what it wrote.
    SAY = "say"
    #: Ask what they missed again, with what holds now.
    AGAIN = "again"
    #: They no longer want what they missed.
    DROP = "drop"


class ButtonOpens(StrEnum):
    """What a button opens in place of answering."""

    SIGN_IN = "sign_in"
    #: The task's own settings, and in them what starts it.
    SETTINGS = "settings"
    START = "start"


class ButtonNeeds(StrEnum):
    """What the user has to do on the ask before a button can be pressed."""

    #: Pick one of the options.
    PICK = "pick"
    #: Leave at least one of the actions ticked.
    TICKS = "ticks"


class _Answering(ResponseModel):
    model_config = ConfigDict(frozen=True)

    said: str | None = Field(default=None, description="What confirms it once it is given")
    is_undoable: bool = Field(
        default=False, description="It is held for a moment, so it can be taken back"
    )


class AskButton(_Answering):
    """One way to answer an ask. It answers, or it opens something; every surface draws it and none decides it."""

    label: str
    short: str | None = Field(default=None, description="The label where there is little room")
    is_main: bool = Field(
        default=True, description="It does what is asked; otherwise it is the no beside that"
    )
    answer: LinkAnswer | None = None
    words: str | None = Field(
        default=None, description="What is said with it; with needs pick, that is what was picked"
    )
    opens: ButtonOpens | None = None
    needs: ButtonNeeds | None = None
    label_until: str | None = Field(
        default=None, description="The label while what it needs is missing; null hides it then"
    )
    label_chosen: str | None = Field(
        default=None,
        description="The label for what was picked, or for a part of what can be ticked, which stands for {chosen}",
    )


class FieldTakes(StrEnum):
    """What a field is for, beyond any words at all."""

    ADDRESS = "address"


class AskField(_Answering):
    """What words to GAIA are for on an ask."""

    label: str
    send: str = Field(description="The label of the button that sends them")
    takes: FieldTakes | None = Field(
        default=None,
        description="What it is looked over for before it is sent; other words are taken all the same",
    )


class AskTime(ResponseModel):
    """A time an ask can be put off to."""

    model_config = ConfigDict(frozen=True)

    label: str
    at: AwareDatetime
    when: str = Field(description="The hour of it, as it is said beside the label")
    said: str = Field(description="What confirms it once it is chosen")


class AskSlot(ResponseModel):
    """A time the user is free at, to be picked as the answer."""

    model_config = ConfigDict(frozen=True)

    label: str = Field(description="The time by itself: 2:30 PM")
    words: str = Field(description="The answer it stands for: Thu, Dec 17, 2:30 PM")


class AskDay(ResponseModel):
    """A day with the times the user is free at on it."""

    model_config = ConfigDict(frozen=True)

    weekday: str
    day: str = Field(description="Dec 17")
    slots: list[AskSlot]


class AskFreeTimes(ResponseModel):
    """When the user is free for what a question is about, in the days ahead."""

    days: list[AskDay]
    is_calendar_read: bool = Field(
        description="False when their calendar could not say, so no days means nothing"
    )


class AskFaces(ResponseModel):
    """What the people of an ask look like, by their mail address; whoever has no picture is left out."""

    faces: dict[str, str]


class AskWays(ResponseModel):
    """Every way to answer an ask, in the order they are offered; none while GAIA looks into what was asked back.

    Of several main ones the first that can be pressed is the one shown.
    """

    model_config = ConfigDict(frozen=True)

    buttons: list[AskButton] = Field(default_factory=list)
    field: AskField | None = None
    later: list[AskTime] = Field(
        default_factory=list,
        description="When it can be asked again, soonest first, or at any time they pick; empty when it can't wait",
    )


class AskReply(ResponseModel):
    """One person an answer to many goes to, on the thread they asked in."""

    model_config = ConfigDict(frozen=True)

    name: str
    #: What the greeting calls them.
    call_name: str
    address: str
    account_id: str | None = None
    thread_id: str
    #: How they asked.
    said: str


class AskDraft(ResponseModel):
    """A mail GAIA wrote that goes out when the user says so."""

    model_config = ConfigDict(frozen=True)

    #: Who it goes to by name, as the thread names them, and what they are called in a sentence.
    to_name: str
    call_name: str
    to: list[str]
    cc: list[str] = Field(default_factory=list)
    subject: str
    body: str
    #: Everyone who gets it, each with their own greeting; empty for a mail to one thread.
    replies: list[AskReply] = Field(default_factory=list)
    #: The user changed the words here, and the mail program does not have them yet.
    is_reworded: bool = False


class LastAnswer(ResponseModel):
    """What the user last answered to what a task asked, and where."""

    model_config = ConfigDict(frozen=True)

    #: What it was for: the ask by its id, or each approval by its own.
    about: list[str]
    answer: LinkAnswer
    #: Their answer, or what they changed a text to before they said yes to it.
    words: str | None = None
    #: The chat they gave it in; None when it was given anywhere else.
    given_in: ConversationSource | None = None
    at: datetime


class PutOffAsk(OwnedDocument):
    """An ask the user wants to hear again later."""

    task_id: NonBlankStr
    #: A digest of what was put off: anything else the task asks shows at once.
    asked: NonBlankStr
    until: datetime


class PutOffAskUpdate(BaseModel):
    """The one part of it that changes."""

    model_config = ConfigDict(extra="forbid")

    until: datetime | None = None


class KeptAsk(OwnedDocument):
    """What GAIA prepared for the user to say yes to, as it is kept on the task."""

    task_id: NonBlankStr
    #: None when the question says it all.
    happened: NonBlankStr | None = None
    question: NonBlankStr
    #: Why GAIA wrote or asks it this way; None when that is plain.
    because: str | None = None
    facts: list[AskFact] = Field(default_factory=list)
    mail: AskMail | None = None
    #: None when the question itself is what is asked.
    draft: AskDraft | None = None
    #: What GAIA made, as it told them, when all that is asked is to read it.
    result: str | None = None
    #: What GAIA has or did so far, whole, as markdown, when it stopped to ask.
    found: str | None = None
    #: The answers to pick from side by side, when facts tell them apart.
    options: list[AskOption] = Field(default_factory=list)
    #: How long the thing takes, when the answer is a time for it in the user's calendar.
    takes_minutes: PositiveInt | None = None
    #: The files, artifacts and images GAIA made that are to be looked at with it.
    files: list[MadeFile] = Field(default_factory=list)
    #: What the user answered to earlier questions of the task; the next ask of it takes them over.
    answered: list[AskStep] = Field(default_factory=list)
    #: A yes agrees to or promises something in the user's name, so it is theirs to weigh by itself.
    commits: bool = False
    #: What a reply does, so yeses to the same kind can be counted; None for what is no reply.
    reply_kind: ReplyKind | None = None
    #: The user said yes: it goes out then, unless they take it back before.
    send_at: datetime | None = None
    #: Why the last yes did not go out, as the user reads it.
    problem: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime | None = None

    @model_validator(mode="after")
    def _it_reads_or_sends(self) -> Self:
        if self.draft is not None and self.result is not None:
            raise ValueError("an ask is a mail to send or a result to read, not both")
        if self.send_at is not None and self.draft is None:
            raise ValueError("only a mail can be on its way out")
        return self


class KeptAskUpdate(BaseModel):
    """The parts of an ask that change while its words stay."""

    model_config = ConfigDict(extra="forbid")

    draft: AskDraft | None = None
    send_at: datetime | None = None
    problem: str | None = None
    answered: list[AskStep] | None = None
    files: list[MadeFile] | None = None
