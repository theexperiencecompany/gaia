"""Microsoft Graph v1.0 mail payloads, and the arguments of the Outlook tools that send by message id.

Reference: https://learn.microsoft.com/en-us/graph/api/resources/message
"""

from pydantic import BaseModel, ConfigDict, Field

OUTLOOK_OWN_MAILBOX = "me"


class OutlookMessageArguments(BaseModel):
    """What OUTLOOK_SEND_DRAFT, OUTLOOK_REPLY_EMAIL and OUTLOOK_FORWARD_MESSAGE act on."""

    model_config = ConfigDict(extra="ignore")

    message_id: str
    user_id: str = OUTLOOK_OWN_MAILBOX


class _GraphModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


class GraphEmailAddress(_GraphModel):
    """A mailbox; an unresolved or group recipient has only a name."""

    name: str | None = None
    address: str | None = None


class GraphRecipient(_GraphModel):
    """One recipient of a message."""

    email_address: GraphEmailAddress = Field(alias="emailAddress")


class GraphItemBody(_GraphModel):
    """A message body, contentType being text or html."""

    content_type: str = Field(alias="contentType")
    content: str = ""


class GraphAttachment(_GraphModel):
    """One attached file or item, under $select=id,name,size,lastModifiedDateTime."""

    id: str
    name: str
    size: int
    last_modified: str | None = Field(alias="lastModifiedDateTime")


class GraphMessageParties(_GraphModel):
    """Who a message is between; a draft may have no sender yet."""

    sender: GraphRecipient | None = Field(default=None, alias="from")
    to: list[GraphRecipient] = Field(alias="toRecipients")
    cc: list[GraphRecipient] = Field(alias="ccRecipients")
    is_draft: bool = Field(alias="isDraft")


class GraphMessage(GraphMessageParties):
    """A whole message; what a send would deliver is required, so none of it can go missing unseen."""

    bcc: list[GraphRecipient] = Field(alias="bccRecipients")
    reply_to: list[GraphRecipient] = Field(alias="replyTo")
    subject: str | None
    body: GraphItemBody
    conversation_id: str | None = Field(default=None, alias="conversationId")
    attachments: list[GraphAttachment]
    more_attachments: str | None = Field(default=None, alias="attachments@odata.nextLink")


class GraphConversation(_GraphModel):
    """The messages of one conversation."""

    value: list[GraphMessageParties]
