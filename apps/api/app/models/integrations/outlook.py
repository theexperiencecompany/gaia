"""Microsoft Graph's mail, as GAIA reads it, and the arguments that name one of its messages.

References: https://learn.microsoft.com/en-us/graph/api/resources/message,
https://learn.microsoft.com/en-us/graph/api/resources/attachment,
https://learn.microsoft.com/en-us/graph/api/resources/fileattachment
"""

from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field

from app.constants.integrations import OUTLOOK_OWN_MAILBOX


class OutlookMessageArguments(BaseModel):
    """OUTLOOK_SEND_DRAFT and OUTLOOK_FORWARD_MESSAGE: the message, by an id only its mailbox knows."""

    model_config = ConfigDict(extra="ignore")

    message_id: str
    #: Whose mailbox it is in: the account's own, or a shared one by its address.
    user_id: str = OUTLOOK_OWN_MAILBOX

    @property
    def path(self) -> str:
        """Where Graph has the message, each id escaped into one segment, so none can reach another address."""
        is_own = self.user_id == OUTLOOK_OWN_MAILBOX
        mailbox = self.user_id if is_own else f"users/{quote(self.user_id, safe='')}"
        return f"{mailbox}/messages/{quote(self.message_id, safe='')}"


class OutlookAddress(BaseModel):
    """Graph emailAddress."""

    model_config = ConfigDict(extra="ignore")

    name: str | None = None
    address: str | None = None


class OutlookRecipient(BaseModel):
    """Graph recipient."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    email_address: OutlookAddress = Field(default_factory=OutlookAddress, alias="emailAddress")


class OutlookBody(BaseModel):
    """Graph itemBody, HTML unless text was asked for."""

    model_config = ConfigDict(extra="ignore")

    content: str = ""


class OutlookMessage(BaseModel):
    """Graph message, as far as a draft shows it."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    subject: str | None = None
    body: OutlookBody = Field(default_factory=OutlookBody)
    sender: OutlookRecipient | None = Field(default=None, alias="from")
    to: list[OutlookRecipient] = Field(default_factory=list, alias="toRecipients")
    cc: list[OutlookRecipient] = Field(default_factory=list, alias="ccRecipients")
    bcc: list[OutlookRecipient] = Field(default_factory=list, alias="bccRecipients")


class OutlookAttachment(BaseModel):
    """Graph attachment: a file, or an attached mail or a link to a cloud file, which have no bytes."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    id: str
    name: str | None = None
    content_type: str | None = Field(default=None, alias="contentType")
    size: int | None = None
    is_inline: bool = Field(default=False, alias="isInline")
    #: Only a file has these, and only when it is read by itself.
    content_id: str | None = Field(default=None, alias="contentId")
    content_bytes: str | None = Field(default=None, alias="contentBytes")


class OutlookAttachmentsPage(BaseModel):
    """One page of a message's attachments; next_link is the whole address of the one after it."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    value: list[OutlookAttachment] = Field(default_factory=list)
    next_link: str | None = Field(default=None, alias="@odata.nextLink")
