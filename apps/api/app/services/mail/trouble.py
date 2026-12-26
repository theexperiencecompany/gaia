"""Why a mail reached nobody, read from Gmail's refusal of it or from the notice that brings it back."""

from collections.abc import Mapping
import re
from typing import Final

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, ValidationError

from app.constants.tasks import MailTrouble
from app.models.execute_models import DispatchError, DispatchErrorKind
from app.models.hil_models import MailEnd
from app.models.workflow_execution_models import parse_result
from app.services.mail.own_mail import mailbox

#: What names each trouble: the code mail servers give it (RFC 3463), then how Gmail and others word it.
_SIGNS: Final[tuple[tuple[MailTrouble, re.Pattern[str]], ...]] = tuple(
    (trouble, re.compile(signs, re.IGNORECASE))
    for trouble, signs in (
        (
            MailTrouble.NO_SUCH_ADDRESS,
            r"\b5\.1\.(?:0|1|2|3|6|10)\b|address not found|address (?:couldn't|could not) be found"
            r"|does(?:n't| not) exist|no such (?:user|address|recipient|mailbox)|user unknown"
            r"|unknown user|invalid to header|invalid (?:recipient|email|address)|mailbox not found",
        ),
        (
            MailTrouble.INBOX_FULL,
            r"\b[45]\.2\.2\b|(?:inbox|mailbox) (?:is )?full|over ?quota|out of storage",
        ),
        (MailTrouble.TOO_LARGE, r"\b5\.(?:2|3)\.(?:3|4)\b|too (?:large|big)|size limit"),
        (
            MailTrouble.LIMIT,
            r"\b5\.4\.5\b|sending limit|limit exceeded|too many (?:messages|recipients)",
        ),
        (
            MailTrouble.TURNED_AWAY,
            r"\b5\.7\.\d+\b|message (?:was )?(?:blocked|rejected)|access denied",
        ),
    )
)
_SIGNED_OUT: Final = frozenset(
    {
        DispatchErrorKind.NOT_CONNECTED,
        DispatchErrorKind.ACCOUNT_EXPIRED,
        DispatchErrorKind.UNKNOWN_ACCOUNT,
    }
)
#: Who writes the notice that a mail could not be delivered.
_POSTMASTERS: Final = ("mailer-daemon@", "postmaster@")
#: What such a notice says once the mail is given up, and while the server is still trying.
_GIVEN_UP: Final = re.compile(
    r"\(failure\)|undeliver|returned mail|delivery (?:has )?fail|action: failed"
    r"|(?:not|n't) (?:be )?delivered",
    re.IGNORECASE,
)
_STILL_TRYING: Final = re.compile(
    r"\(delay\)|delivery (?:incomplete|delayed|is delayed)|will (?:retry|keep trying)"
    r"|action: delayed",
    re.IGNORECASE,
)
_FAILED_RECIPIENTS: Final = "x-failed-recipients"
_ADDRESS: Final = re.compile(r"[\w.+%-]+@[\w-]+(?:\.[\w-]+)+")


class _SentBack(BaseModel):
    """What a Gmail sending tool answers with; the message sits at the top or in one of two envelopes."""

    model_config = ConfigDict(extra="ignore")

    thread_id: str | None = Field(
        default=None, validation_alias=AliasChoices("threadId", "thread_id")
    )
    data: "_SentBack | None" = None
    response_data: "_SentBack | None" = None

    @property
    def thread(self) -> str | None:
        inner = self.data or self.response_data
        return self.thread_id or (inner.thread if inner is not None else None)


class _Header(BaseModel):
    name: str
    value: str | None = None


class _Part(BaseModel):
    headers: list[_Header] | None = None


class _Notice(BaseModel):
    """The slice of a new-message event a delivery notice is read from."""

    model_config = ConfigDict(extra="ignore")

    sender: str | None = None
    subject: str | None = None
    message_text: str | None = None
    thread_id: str | None = None
    payload: _Part | None = None

    def header(self, name: str) -> str:
        """Return a header's value, name given in lower case; empty when the event carries none."""
        headers = self.payload.headers if self.payload is not None else None
        return next((h.value or "" for h in headers or () if h.name.lower() == name), "")


class ReturnedMail(BaseModel):
    """A mail that came back: where it had gone out, to whom, and why nobody has it."""

    model_config = ConfigDict(frozen=True)

    thread_id: str | None
    address: str | None
    why: MailTrouble | None


def trouble_in(said: str) -> MailTrouble | None:
    """Name the trouble a mail server's or Gmail's words are about; None when they name none we know."""
    return next((trouble for trouble, signs in _SIGNS if signs.search(said)), None)


def went_out(output: object) -> MailEnd:
    """Return where a mail went out, from what its tool answered."""
    said = parse_result(output) if isinstance(output, str) else output
    try:
        return MailEnd(thread_id=_SentBack.model_validate(said).thread)
    except ValidationError:
        # It went out all the same; one that comes back is then known by its address alone.
        return MailEnd()


def refused(error: DispatchError | None) -> MailEnd:
    """Return why a mail never went out, from the error its call ended in."""
    if error is None:
        return MailEnd(is_undelivered=True)
    if error.kind in (DispatchErrorKind.TIMEOUT, DispatchErrorKind.INTERRUPTED):
        return MailEnd(is_undelivered=True, why=MailTrouble.UNSURE)
    if error.kind in _SIGNED_OUT:
        return MailEnd(is_undelivered=True, why=MailTrouble.SIGNED_OUT)
    return MailEnd(is_undelivered=True, why=trouble_in(error.detail))


def returned_mail(event: Mapping[str, object]) -> ReturnedMail | None:
    """Read a new message as the notice that a mail reached nobody; None for any other, one still being tried included."""
    try:
        notice = _Notice.model_validate(event)
    except ValidationError:
        return None
    if not mailbox(notice.sender or "").startswith(_POSTMASTERS):
        return None
    said = f"{notice.subject or ''}\n{notice.message_text or ''}"
    if _STILL_TRYING.search(said) or not _GIVEN_UP.search(said):
        return None
    named = notice.header(_FAILED_RECIPIENTS) or notice.message_text or ""
    addresses = (each.lower() for each in _ADDRESS.findall(named))
    return ReturnedMail(
        thread_id=notice.thread_id,
        address=next((each for each in addresses if not each.startswith(_POSTMASTERS)), None),
        why=trouble_in(said),
    )
