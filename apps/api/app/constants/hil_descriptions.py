"""How a gated call reads on its approval card: its action as one line, and the facts to show.

Keyed by the same tool names as hil_destructive_tools.py. A tool without an entry
falls back to its humanised name, a title-like argument and its short arguments
(services/hil/describe.py), so this table only needs the tools people meet most.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
import re
from typing import Final

from app.constants.browser import (
    SUBMIT_COST_ARGUMENT,
    SUBMIT_KIND_ARGUMENT,
    SUBMIT_SITE_ARGUMENT,
    SUBMIT_STEP_ARGUMENT,
    BrowserTool,
)

_TO_RECIPIENTS = " to {recipients}"
_TITLE = " {title}"
#: The facts of a payment a card shows as its price, where it has a place for one.
COST_LABELS: Final = frozenset({"Price", "Made up of", "Paid with"})
#: "C08ABCDEF12": a channel or a person as Slack numbers them.
_SLACK_ID = re.compile(r"[CDGUW][A-Z0-9]+")


class DetailRole(StrEnum):
    """What an argument is to the action, which decides where the sentence places it."""

    RECIPIENTS = "recipients"
    TITLE = "title"
    PLACE = "place"
    WHEN = "when"
    CONTENT = "content"
    OTHER = "other"


# Roles the sentence names, so their values are not repeated as detail lines.
HIL_SENTENCE_ROLES = frozenset(
    {DetailRole.RECIPIENTS, DetailRole.TITLE, DetailRole.PLACE, DetailRole.WHEN}
)


@dataclass(frozen=True)
class DetailField:
    """One labelled fact, read from every listed argument key that has a value."""

    label: str
    keys: tuple[str, ...]
    role: DetailRole = DetailRole.OTHER
    #: What a value is called to the person deciding, where the argument's own word is a code.
    words: Mapping[str, str] = field(default_factory=dict)
    #: A value like this is an app's own id: it stays a detail, for no sentence can name it.
    code: re.Pattern[str] | None = None


@dataclass(frozen=True)
class ToolDescription:
    """The plain-language phrasing of one gated tool.

    phrase is the sentence in parts; a part's {role} slot fills from the field with that
    role, and a part whose slot has no value is left out ("add", " {title}", " for {when}").
    """

    action: str
    phrase: tuple[str, ...]
    fields: tuple[DetailField, ...] = ()


_EMAIL_TO = DetailField("To", ("recipient_email", "extra_recipients"), DetailRole.RECIPIENTS)
_EMAIL_CC = DetailField("Cc", ("cc",))
_EMAIL_BCC = DetailField("Bcc", ("bcc",))
_EMAIL_SUBJECT = DetailField("Subject", ("subject",), DetailRole.TITLE)
_EMAIL_BODY = DetailField("Message", ("body",), DetailRole.CONTENT)
_INSTRUCTIONS = DetailField("New instructions", ("content",), DetailRole.CONTENT)
_NEW_TASKS = "tasks[]."
_CHANGES = "changes[]."
_EVENTS = "events[]."

# The gate reads the draft, so these fields are the email it holds (hil/draft_send.py).
_SEND_A_DRAFT = ToolDescription(
    "Send a saved email draft",
    ("send your saved draft", _TO_RECIPIENTS, " about {title}"),
    (
        DetailField("To", ("to",), DetailRole.RECIPIENTS),
        _EMAIL_CC,
        _EMAIL_BCC,
        _EMAIL_SUBJECT,
        _EMAIL_BODY,
    ),
)

HIL_TOOL_DESCRIPTIONS: dict[str, ToolDescription] = {
    "GMAIL_SEND_EMAIL": ToolDescription(
        "Send an email",
        ("email", " {recipients}", " about {title}"),
        (_EMAIL_TO, _EMAIL_CC, _EMAIL_SUBJECT, _EMAIL_BODY),
    ),
    "GMAIL_REPLY_TO_THREAD": ToolDescription(
        "Reply to an email",
        ("reply", _TO_RECIPIENTS),
        (_EMAIL_TO, DetailField("Message", ("message_body", "body"), DetailRole.CONTENT)),
    ),
    "GMAIL_FORWARD_MESSAGE": ToolDescription(
        "Forward an email",
        ("forward the email", _TO_RECIPIENTS),
        (
            DetailField("To", ("recipients",), DetailRole.RECIPIENTS),
            _EMAIL_CC,
            _EMAIL_BCC,
            DetailField("Note", ("additional_text",), DetailRole.CONTENT),
        ),
    ),
    "GMAIL_SEND_DRAFT": _SEND_A_DRAFT,
    "OUTLOOK_SEND_DRAFT": _SEND_A_DRAFT,
    "OUTLOOK_SEND_EMAIL": ToolDescription(
        "Send an email",
        ("email", " {recipients}", " about {title}"),
        (
            DetailField("To", ("to",), DetailRole.RECIPIENTS),
            DetailField("Cc", ("cc_emails",)),
            DetailField("Bcc", ("bcc_emails",)),
            _EMAIL_SUBJECT,
            _EMAIL_BODY,
        ),
    ),
    "GMAIL_DELETE_MESSAGE": ToolDescription(
        "Permanently delete an email", ("permanently delete an email",)
    ),
    "GMAIL_DELETE_THREAD": ToolDescription(
        "Permanently delete an email thread", ("permanently delete an email thread",)
    ),
    "GMAIL_BATCH_DELETE_MESSAGES": ToolDescription(
        "Permanently delete several emails", ("permanently delete several emails",)
    ),
    "GMAIL_DELETE_DRAFT": ToolDescription("Delete an email draft", ("delete an email draft",)),
    "SLACK_SEND_MESSAGE": ToolDescription(
        "Send a Slack message",
        ("send a Slack message", " to {recipients}"),
        (
            DetailField("Channel", ("channel",), DetailRole.RECIPIENTS, code=_SLACK_ID),
            DetailField(
                "Message", ("markdown_text", "text", "blocks[].text.text"), DetailRole.CONTENT
            ),
        ),
    ),
    "NOTION_INSERT_MARKDOWN": ToolDescription(
        "Add text to a Notion page",
        ("add text to a Notion page",),
        (DetailField("Text", ("markdown",), DetailRole.CONTENT),),
    ),
    "connect_integration": ToolDescription(
        "Connect an integration",
        ("connect", _TITLE),
        (
            DetailField("Name", ("integration_ids",), DetailRole.TITLE),
            DetailField("Server URL", ("server_url",)),
        ),
    ),
    "disconnect_integration": ToolDescription(
        "Disconnect an integration", ("disconnect an integration",)
    ),
    "publish_integration": ToolDescription(
        "Publish an integration",
        ("publish", _TITLE),
        (DetailField("Integration", ("integration_id",), DetailRole.TITLE),),
    ),
    "unpublish_integration": ToolDescription(
        "Unpublish an integration",
        ("unpublish", _TITLE),
        (DetailField("Integration", ("integration_id",), DetailRole.TITLE),),
    ),
    BrowserTool.SUBMIT: ToolDescription(
        "Finish a step in the browser",
        ("finish", _TITLE, " on {place}"),
        (
            DetailField("Step", (SUBMIT_STEP_ARGUMENT,), DetailRole.TITLE),
            DetailField("Site", (SUBMIT_SITE_ARGUMENT,), DetailRole.PLACE),
            DetailField("Final step", (SUBMIT_KIND_ARGUMENT,)),
            DetailField("Price", (f"{SUBMIT_COST_ARGUMENT}.total",)),
            DetailField("Made up of", (f"{SUBMIT_COST_ARGUMENT}.parts",)),
            DetailField("Paid with", (f"{SUBMIT_COST_ARGUMENT}.paid_with",)),
            # GAIA's words for the user, never a text that goes out: changing it changes nothing.
            DetailField("What it does", ("why",)),
        ),
    ),
    "send_notification": ToolDescription(
        "Send a notification",
        ("send a notification", " titled {title}"),
        (
            DetailField("Title", ("title",), DetailRole.TITLE),
            DetailField("Message", ("message",), DetailRole.CONTENT),
        ),
    ),
    "GOOGLECALENDAR_CUSTOM_CREATE_EVENT": ToolDescription(
        "Add a calendar event",
        ("add", _TITLE, " to your calendar", " for {when}"),
        (
            DetailField("Event", (f"{_EVENTS}summary",), DetailRole.TITLE),
            DetailField("When", (f"{_EVENTS}start_datetime",), DetailRole.WHEN),
            DetailField("Guests", (f"{_EVENTS}attendees",)),
            DetailField("Where", (f"{_EVENTS}location",)),
        ),
    ),
    "GOOGLECALENDAR_CUSTOM_PATCH_EVENT": ToolDescription(
        "Change a calendar event",
        ("change an event in your calendar", " to {title}", " at {place}"),
        (
            DetailField("New title", ("summary",), DetailRole.TITLE),
            DetailField("Where", ("location",), DetailRole.PLACE),
            DetailField("Guests", ("attendees",)),
            DetailField("Starts", ("start_datetime",)),
            DetailField("Ends", ("end_datetime",)),
            DetailField("Mail to guests", ("send_updates",)),
            DetailField("Notes", ("description",), DetailRole.CONTENT),
        ),
    ),
    "GOOGLECALENDAR_CUSTOM_ADD_RECURRENCE": ToolDescription(
        "Make a calendar event repeat",
        ("make an event in your calendar repeat", " until {when}"),
        (
            DetailField("Until", ("until_date",), DetailRole.WHEN),
            DetailField("How often", ("frequency",)),
            DetailField("Every", ("interval",)),
            DetailField("Days", ("by_day",)),
            DetailField("Times", ("count",)),
        ),
    ),
    "GOOGLEDOCS_CUSTOM_DELETE_DOC": ToolDescription(
        "Permanently delete a Google document", ("permanently delete a Google document",)
    ),
    "LINKEDIN_CUSTOM_ADD_COMMENT": ToolDescription(
        "Comment on a LinkedIn post",
        ("comment on a LinkedIn post",),
        (DetailField("Comment", ("comment_text",), DetailRole.CONTENT),),
    ),
    "GOOGLECALENDAR_DELETE_EVENT": ToolDescription(
        "Delete a calendar event", ("delete an event from your calendar",)
    ),
    "create_tasks": ToolDescription(
        "Add tasks",
        ("add", _TITLE, " to your tasks", " for {when}"),
        (
            DetailField("Title", (f"{_NEW_TASKS}title",), DetailRole.TITLE),
            DetailField(
                "Who does it", (f"{_NEW_TASKS}who",), words={"user": "You", "gaia": "GAIA"}
            ),
            DetailField("Due", (f"{_NEW_TASKS}due",), DetailRole.WHEN),
            DetailField("Priority", (f"{_NEW_TASKS}priority",)),
            DetailField("Details", (f"{_NEW_TASKS}details",), DetailRole.CONTENT),
        ),
    ),
    "update_tasks": ToolDescription(
        "Change tasks",
        ("change your tasks",),
        (
            DetailField("New title", (f"{_CHANGES}title",)),
            DetailField("Due", (f"{_CHANGES}due",), DetailRole.WHEN),
            DetailField("Priority", (f"{_CHANGES}priority",)),
            DetailField("Details", (f"{_CHANGES}details",), DetailRole.CONTENT),
        ),
    ),
    "complete_tasks": ToolDescription("Finish tasks", ("finish your tasks",)),
    "delete_tasks": ToolDescription("Delete tasks", ("delete tasks",)),
    "run_task": ToolDescription("Start a task", ("start a task",)),
    "start_task_when": ToolDescription("Change when a task starts", ("change when a task starts",)),
    "stop_starting_task": ToolDescription(
        "Change when a task starts", ("change when a task starts",)
    ),
    "TWITTER_CREATION_OF_A_POST": ToolDescription(
        "Post on X",
        ("post on X",),
        (DetailField("Post", ("text",), DetailRole.CONTENT),),
    ),
    "update_user_instructions": ToolDescription(
        "Change your saved instructions for GAIA",
        ("change your saved instructions",),
        (DetailField("Applies to", ("scope",)), _INSTRUCTIONS),
    ),
    "grant_standing_permission": ToolDescription(
        "Stop asking before an action",
        ("stop asking before", " {place}"),
        (
            DetailField("For", ("integration", "tool"), DetailRole.PLACE),
            DetailField("Reaches", ("scope",)),
            DetailField("Your words", ("grant",), DetailRole.CONTENT),
        ),
    ),
    "revoke_standing_permission": ToolDescription(
        "Ask again before an action",
        ("ask again before the actions of permission", _TITLE),
        (DetailField("Permission", ("permission_id",), DetailRole.TITLE),),
    ),
    "update_integration_instructions": ToolDescription(
        "Change GAIA's instructions for an integration",
        ("change my instructions", " for {place}"),
        (DetailField("Integration", ("integration_id",), DetailRole.PLACE), _INSTRUCTIONS),
    ),
}

# Argument keys a tool with no entry names in its sentence, first match wins.
HIL_FALLBACK_TITLE_KEYS = ("title", "name", "summary", "subject")
# Detail lines shown at most for a tool with no entry, whose arguments nobody chose from.
HIL_DESCRIPTION_MAX_DETAILS = 3
# A plain value (an address, a title) is cut here.
HIL_DESCRIPTION_VALUE_CHARS = 80
# A list value shows this many items, then "and N more".
HIL_DESCRIPTION_MAX_LIST_ITEMS = 4
