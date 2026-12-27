"""An outbox row as stored, and the payload each kind of effect carries.

Each payload model names its effect, so the row's effect is derived from the payload it is
written with and a row can never carry one effect's arguments under another's name.
"""

from datetime import datetime, timedelta
from enum import StrEnum
from typing import Annotated, ClassVar, override

from pydantic import AliasChoices, AwareDatetime, BaseModel, ConfigDict, Field, JsonValue

from app.constants.email import EmailKind
from app.constants.hil import ApprovalDecision
from app.constants.notifications import ProactiveMessageClass
from app.constants.outbox import OutboxEffect, OutboxStatus
from app.constants.payments import SubscriptionTaskSync
from app.models.document_models import StoredDocument
from app.models.email_models import EmailMessage
from app.models.field_types import Int32, NonBlankStr
from app.models.payment_models import Seller
from app.models.tell_models import Tell
from app.models.workflow_models import TriggerType
from shared.py.analytics.context import AnalyticsContext

# A row written before Apple was a seller carries the old name, and must still run after a deploy.
SubscriptionId = Annotated[
    str, Field(validation_alias=AliasChoices("subscription_id", "dodo_subscription_id"))
]


class OutboxDocument(StoredDocument):
    """An effect a committed change owes, and how far running it has got."""

    effect: OutboxEffect
    key: NonBlankStr
    payload: dict[str, JsonValue]
    user_id: str | None = None
    ordering_key: NonBlankStr | None = None
    status: OutboxStatus = OutboxStatus.PENDING
    attempts: Int32 = 0


class OutboxUpdate(BaseModel):
    """No field is settable by update: a row moves only through the repository's named claim and settle writes."""

    model_config = ConfigDict(extra="forbid")


class OutboxPayload(BaseModel):
    """The arguments of one effect; a subclass names the effect it is for."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    effect: ClassVar[OutboxEffect]

    def ordering_key(self) -> str | None:
        """Name the rows this one must run after, in write order; None when its order does not matter."""
        return None


class Owed(BaseModel):
    """One effect a change owes, and the key naming the fact it is owed for, so a replay owes nothing new."""

    model_config = ConfigDict(frozen=True)

    payload: OutboxPayload
    key: NonBlankStr
    #: How long it is held back before it first runs.
    wait: timedelta = timedelta()


class SubscriptionWelcomeEmail(OutboxPayload):
    """Welcome a user whose subscription was just created."""

    effect: ClassVar[OutboxEffect] = OutboxEffect.SUBSCRIPTION_WELCOME_EMAIL

    user_id: str
    subscription_id: SubscriptionId


class SubscriptionAutomationSync(OutboxPayload):
    """Move the user's automation the way a billing change said to."""

    effect: ClassVar[OutboxEffect] = OutboxEffect.SUBSCRIPTION_WORKFLOW_SYNC

    user_id: str
    sync: SubscriptionTaskSync

    @override
    def ordering_key(self) -> str | None:
        """Order one user's moves: a resume must never overtake the pause written before it."""
        return f"{self.effect.value}:{self.user_id}"


class InboxDeskProvision(OutboxPayload):
    """Hand a newly paying user's Inbox desk to the worker that arms it."""

    effect: ClassVar[OutboxEffect] = OutboxEffect.INBOX_DESK_PROVISION

    user_id: str


class PaidPersonSync(OutboxPayload):
    """Set the person's paid state from their subscription row as it stands when this runs."""

    effect: ClassVar[OutboxEffect] = OutboxEffect.PAID_PERSON_SYNC

    user_id: str
    subscription_id: SubscriptionId
    seller: Seller = Seller.DODO


class SellerOverlap(OutboxPayload):
    """Check whether a user now pays, or could be charged by, both sellers, and settle it."""

    effect: ClassVar[OutboxEffect] = OutboxEffect.SELLER_OVERLAP

    user_id: str


class AppleEndedEmail(OutboxPayload):
    """Tell someone their Pro through Apple ended, and that they can subscribe on the web."""

    effect: ClassVar[OutboxEffect] = OutboxEffect.APPLE_ENDED_EMAIL

    user_id: str
    subscription_id: str


class UserEmail(BaseModel):
    """Which user an owed email goes to, what it is, and when it was owed."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    user_id: str
    kind: EmailKind
    step: str | None
    owed_at: AwareDatetime


class OutboundEmail(OutboxPayload):
    """Send one rendered email; about is None when it goes to no user, or was owed before it was kept."""

    effect: ClassVar[OutboxEffect] = OutboxEffect.EMAIL

    message: EmailMessage
    about: UserEmail | None = None


class SupportEmails(OutboxPayload):
    """Email a stored support request: to each support address, then the user's confirmation."""

    effect: ClassVar[OutboxEffect] = OutboxEffect.SUPPORT_EMAILS

    request_id: str
    ticket_id: str
    support_emails: list[str]


class ProviderAccountRevoke(OutboxPayload):
    """Revoke the provider account a reconnect replaced; until it runs, the old grant stays live."""

    effect: ClassVar[OutboxEffect] = OutboxEffect.PROVIDER_ACCOUNT_REVOKE

    connected_account_id: str


class TaskRunStart(OutboxPayload):
    """Hand a run that was just started to a worker."""

    effect: ClassVar[OutboxEffect] = OutboxEffect.TASK_RUN

    run_id: str
    #: The worker queue its task runs on; None is the shared one.
    queue: str | None = None


class TaskReminder(OutboxPayload):
    """Ring a reminder that came due, or follow up on one that was ignored."""

    effect: ClassVar[OutboxEffect] = OutboxEffect.TASK_REMINDER

    user_id: str
    task_id: str
    #: When it rang; a reminder rung again since makes this one out of date.
    rang_at: AwareDatetime
    is_follow_up: bool = False


class TellOwed(OutboxPayload):
    """Hand a message for the user to the writer; the tell's own id keeps it to once."""

    effect: ClassVar[OutboxEffect] = OutboxEffect.TELL

    tell: Tell


class TaskAsksWithdrawal(OutboxPayload):
    """Take back the approvals a finished or taken back task was waiting for."""

    effect: ClassVar[OutboxEffect] = OutboxEffect.TASK_ASKS

    user_id: str
    task_id: str


class TaskDraftSend(OutboxPayload):
    """Send the mail the user said yes to, unless they took it back or it is no longer that mail."""

    effect: ClassVar[OutboxEffect] = OutboxEffect.TASK_DRAFT_SEND

    user_id: str
    task_id: str
    #: The yes it goes out on, by the time it was held back to.
    send_at: AwareDatetime
    #: No yes was asked for: the user lets GAIA send this kind of reply.
    by_itself: bool = False


class ApprovalAnswer(OutboxPayload):
    """Give the user's answer to calls a task stopped at, unless they took it back."""

    effect: ClassVar[OutboxEffect] = OutboxEffect.APPROVAL_ANSWER

    user_id: str
    task_id: str
    approval_ids: list[str]
    decision: ApprovalDecision
    #: The one thing it says, in the user's own words; None leaves it as GAIA wrote it.
    words: str | None = None
    #: The same for several: the words of each one they changed, by its approval.
    words_for: dict[str, str] = Field(default_factory=dict)
    #: The files it goes without, by the ids their cards have.
    without_files: list[str] = Field(default_factory=list)
    #: The answer it is, by the time it was held back to.
    answer_at: AwareDatetime
    #: Who gave it and where, so it is counted as theirs.
    given_in: AnalyticsContext


class QuestionAnswer(OutboxPayload):
    """Give a task the user's answer to its question, unless they took it back."""

    effect: ClassVar[OutboxEffect] = OutboxEffect.QUESTION_ANSWER

    user_id: str
    wait_id: str
    text: str
    #: The answer it is, by the time it was held back to.
    answer_at: AwareDatetime
    #: Who gave it and where, so it is counted as theirs.
    given_in: AnalyticsContext


class TaskOffer(OutboxPayload):
    """Work out what GAIA could take off a to-do the user just wrote."""

    effect: ClassVar[OutboxEffect] = OutboxEffect.TASK_OFFER

    user_id: str
    task_id: str


class TaskHeldResults(OutboxPayload):
    """Tell the user what a task held for the brief, since its results now come at once."""

    effect: ClassVar[OutboxEffect] = OutboxEffect.TASK_HELD_RESULTS

    user_id: str
    task_id: str


class TaskMessage(OutboxPayload):
    """Say what a task's own code wrote to the user, in its chat and where they read."""

    effect: ClassVar[OutboxEffect] = OutboxEffect.TASK_MESSAGE

    user_id: str
    task_id: str
    #: What the message is about; the user hears of it once.
    about: NonBlankStr
    message: NonBlankStr
    message_class: ProactiveMessageClass
    trigger_type: TriggerType


class TaskListenerSync(OutboxPayload):
    """Bring what an app is asked to send in line with a trigger: let go of ids, or ask again."""

    effect: ClassVar[OutboxEffect] = OutboxEffect.TASK_LISTENER

    user_id: str
    trigger_id: str
    trigger_name: str
    #: The provider's instances the trigger no longer needs.
    released: list[str] = []
    #: The task is open again, so the app must be asked to send its events once more.
    is_wanted: bool = False


class AccountDeletionTask(StrEnum):
    """One thing that ends when an account is locked for deletion; each is retried on its own."""

    END_SUBSCRIPTION = "end_subscription"
    DISCONNECT_APPS = "disconnect_apps"
    UNLINK_CHATS = "unlink_chats"
    STOP_WORK = "stop_work"
    TELL_OWNER = "tell_owner"


class AccountDeletionWork(OutboxPayload):
    """Do one task of the deletion asked for at requested_at; nothing once that request was taken back."""

    effect: ClassVar[OutboxEffect] = OutboxEffect.ACCOUNT_DELETION

    user_id: str
    requested_at: datetime
    task: AccountDeletionTask


class AccountDeletionEmail(OutboxPayload):
    """Send the email about the deletion asked for at requested_at; nothing once that request was taken back."""

    effect: ClassVar[OutboxEffect] = OutboxEffect.ACCOUNT_DELETION_EMAIL

    user_id: str
    requested_at: datetime
    message: EmailMessage
