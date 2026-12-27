"""The mails a call names by an id because the user's mailbox has them already: a saved draft it sends, or a mail it sends on.

The one place that says how each is reached, by the tool that names it.
"""

from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass
from typing import Final, Protocol

from app.constants.hil import (
    GMAIL_FORWARD_TOOL,
    GMAIL_SEND_DRAFT_TOOL,
    OUTLOOK_FORWARD_TOOL,
    OUTLOOK_SEND_DRAFT_TOOL,
)
from app.models.integrations.gmail import GmailForwardArguments, GmailSendDraftArguments
from app.models.integrations.outlook import OutlookMessageArguments
from app.models.mail_models import DraftEmail
from app.services.mail.draft_reader import (
    read_draft_file,
    read_gmail_draft,
    read_gmail_message,
    read_gmail_message_file,
)
from app.services.mail.draft_writer import rewrite_draft
from app.services.mail.outlook_mail import (
    read_outlook_file,
    read_outlook_mail,
    rewrite_outlook_draft,
)


class _Read(Protocol):
    def __call__(
        self, user_id: str, mail: str, /, *, account: str | None
    ) -> Awaitable[DraftEmail]: ...


class _ReadFile(Protocol):
    def __call__(
        self, user_id: str, mail: str, file_id: str, /, *, account: str | None
    ) -> Awaitable[bytes]: ...


class _Rewrite(Protocol):
    def __call__(
        self,
        user_id: str,
        mail: str,
        /,
        *,
        account: str | None,
        words: str | None,
        without: Collection[str],
    ) -> Awaitable[None]: ...


@dataclass(frozen=True, slots=True)
class HeldMail:
    """How a mail in the user's mailbox is reached: which one the arguments name, what it says, and its files."""

    named_in: Callable[[Mapping[str, object]], str]
    read: _Read
    read_file: _ReadFile


@dataclass(frozen=True, slots=True)
class HeldDraft(HeldMail):
    """A saved draft, which can be changed before it is sent."""

    rewrite: _Rewrite


def _gmail_draft_in(args: Mapping[str, object]) -> str:
    return GmailSendDraftArguments.model_validate(args).draft_id


def _gmail_message_in(args: Mapping[str, object]) -> str:
    return GmailForwardArguments.model_validate(args).message_id


def _outlook_message_in(args: Mapping[str, object]) -> str:
    return OutlookMessageArguments.model_validate(args).path


HELD_DRAFTS: Final[dict[str, HeldDraft]] = {
    GMAIL_SEND_DRAFT_TOOL: HeldDraft(
        _gmail_draft_in, read_gmail_draft, read_draft_file, rewrite_draft
    ),
    OUTLOOK_SEND_DRAFT_TOOL: HeldDraft(
        _outlook_message_in, read_outlook_mail, read_outlook_file, rewrite_outlook_draft
    ),
}
_SENT_ON: Final[dict[str, HeldMail]] = {
    GMAIL_FORWARD_TOOL: HeldMail(_gmail_message_in, read_gmail_message, read_gmail_message_file),
    OUTLOOK_FORWARD_TOOL: HeldMail(_outlook_message_in, read_outlook_mail, read_outlook_file),
}


def held_mail(tool_name: str) -> HeldMail | None:
    """Return how the mail a tool names is reached; None for a tool whose files its own arguments name."""
    return HELD_DRAFTS.get(tool_name) or _SENT_ON.get(tool_name)
