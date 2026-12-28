"""How a gated call reads on its approval card: its action as one line, and the facts to show.

Keyed by the same tool names as hil_destructive_tools.py. A tool without an entry
falls back to its humanised name, a title-like argument and its short arguments
(services/hil/describe.py), so this table only needs the tools people meet most.
"""

from dataclasses import dataclass
from enum import StrEnum

from app.constants.browser import (
    SUBMIT_KIND_ARGUMENT,
    SUBMIT_REFUSAL_ARGUMENT,
    SUBMIT_SESSION_ARGUMENT,
    SUBMIT_SITE_ARGUMENT,
    SUBMIT_STEP_ARGUMENT,
    BrowserTool,
)
from app.constants.connectors import DEFINE_CONNECTOR_TOOL
from app.constants.workflows import CREATE_DRAFTED_WORKFLOW_TOOL

_TO_RECIPIENTS = " to {recipients}"
_TITLE = " {title}"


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


@dataclass(frozen=True)
class ToolDescription:
    """The plain-language phrasing of one gated tool.

    phrase is the sentence in parts; a part's {role} slot fills from the field with that
    role, and a part whose slot has no value is left out ("add", " {title}", " for {when}").
    """

    action: str
    phrase: tuple[str, ...]
    fields: tuple[DetailField, ...] = ()
    # Argument keys that mean nothing to the person deciding: no surface shows them.
    internal: frozenset[str] = frozenset()


_EMAIL_TO = DetailField("To", ("recipient_email", "extra_recipients"), DetailRole.RECIPIENTS)
_EMAIL_CC = DetailField("Cc", ("cc",))
_EMAIL_SUBJECT = DetailField("Subject", ("subject",), DetailRole.TITLE)
_EMAIL_BODY = DetailField("Message", ("body",), DetailRole.CONTENT)
_INSTRUCTIONS = DetailField("New instructions", ("content",), DetailRole.CONTENT)
_TODO_DUE = DetailField("Due date", ("due_date",), DetailRole.WHEN)
_TODO_PRIORITY = DetailField("Priority", ("priority",))
_TODO_LABELS = DetailField("Labels", ("labels",))
_TODO_NOTES = DetailField("Notes", ("description",), DetailRole.CONTENT)
_EVENTS = "events[]."
_SKILL_SUMMARY = "What it does"
_SKILL_TARGET = "Used by"
_SAVE_SKILL = ("save the skill", _TITLE, " for later runs")

HIL_TOOL_DESCRIPTIONS: dict[str, ToolDescription] = {
    DEFINE_CONNECTOR_TOOL: ToolDescription(
        "Replace a connector",
        ("replace your", " {title}", " connector"),
        (
            DetailField("Connector", ("name",), DetailRole.TITLE),
            DetailField("What it does", ("description",), DetailRole.CONTENT),
        ),
    ),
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
            DetailField("To", ("recipient_email",), DetailRole.RECIPIENTS),
            DetailField("Note", ("additional_text",), DetailRole.CONTENT),
        ),
    ),
    # The gate reads the draft, so these fields are the email it holds (hil/draft_send.py).
    "GMAIL_SEND_DRAFT": ToolDescription(
        "Send a saved email draft",
        ("send your saved draft", _TO_RECIPIENTS, " about {title}"),
        (
            DetailField("To", ("to",), DetailRole.RECIPIENTS),
            _EMAIL_CC,
            DetailField("Bcc", ("bcc",)),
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
        ("send a Slack message",),
        (
            DetailField("Channel", ("channel",)),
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
    "execute_workflow": ToolDescription("Run a workflow", ("run a workflow",)),
    BrowserTool.SUBMIT: ToolDescription(
        "Finish a step in the browser",
        ("finish", _TITLE, " on {place}"),
        (
            DetailField("Step", (SUBMIT_STEP_ARGUMENT,), DetailRole.TITLE),
            DetailField("Site", (SUBMIT_SITE_ARGUMENT,), DetailRole.PLACE),
            DetailField("Final step", (SUBMIT_KIND_ARGUMENT,)),
            DetailField("What it does", ("why",), DetailRole.CONTENT),
        ),
        internal=frozenset({SUBMIT_REFUSAL_ARGUMENT, SUBMIT_SESSION_ARGUMENT}),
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
    "create_todo": ToolDescription(
        "Add a todo",
        ("add", _TITLE, " to your todos", " for {when}"),
        (
            DetailField("Title", ("title",), DetailRole.TITLE),
            _TODO_DUE,
            _TODO_PRIORITY,
            _TODO_LABELS,
            _TODO_NOTES,
        ),
    ),
    "update_todo": ToolDescription(
        "Update a todo",
        ("update a todo",),
        (
            DetailField("New title", ("title",)),
            _TODO_DUE,
            _TODO_PRIORITY,
            DetailField("Done", ("completed",)),
            _TODO_LABELS,
            _TODO_NOTES,
        ),
    ),
    "delete_todo": ToolDescription("Delete a todo", ("delete a todo",)),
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
    CREATE_DRAFTED_WORKFLOW_TOOL: ToolDescription(
        "Create a workflow",
        ("create the workflow", _TITLE),
        (
            DetailField("Workflow", ("title",), DetailRole.TITLE),
            DetailField("What it does", ("description",)),
            DetailField("Trigger", ("trigger_config.type",)),
            DetailField("Schedule", ("trigger_config.cron_expression",)),
            DetailField("Event", ("trigger_config.trigger_name",)),
            DetailField("Runs only when", ("runs_only_when",)),
            DetailField("Results", ("delivery",)),
        ),
    ),
    "install_skill_from_github": ToolDescription(
        "Install a skill from GitHub",
        ("install a skill", " from {place}"),
        (
            DetailField("Repository", ("repo_url",), DetailRole.PLACE),
            DetailField("Folder", ("skill_path",)),
            DetailField(_SKILL_TARGET, ("target",)),
        ),
    ),
    "create_skill": ToolDescription(
        "Save a new skill",
        _SAVE_SKILL,
        (
            DetailField("Name", ("name",), DetailRole.TITLE),
            DetailField(_SKILL_SUMMARY, ("description",)),
            DetailField(_SKILL_TARGET, ("target",)),
            DetailField("Instructions", ("instructions",), DetailRole.CONTENT),
        ),
    ),
    "save_learned_skill": ToolDescription(
        "Save a skill from this work",
        _SAVE_SKILL,
        (
            DetailField("Name", ("spec.name",), DetailRole.TITLE),
            DetailField(_SKILL_SUMMARY, ("spec.description",)),
            DetailField(_SKILL_TARGET, ("spec.target",)),
            DetailField("When to use it", ("spec.when_to_use",)),
            DetailField("Needs", ("spec.integrations",)),
            DetailField("Tools", ("spec.steps[].tool",)),
            DetailField("Steps", ("spec.steps[].goal",), DetailRole.CONTENT),
            DetailField("Step notes", ("spec.steps[].notes",), DetailRole.CONTENT),
        ),
    ),
    "update_skill": ToolDescription(
        "Change a saved skill",
        ("change the skill", _TITLE),
        (
            DetailField("Name", ("name",), DetailRole.TITLE),
            DetailField(_SKILL_SUMMARY, ("description",)),
            DetailField(_SKILL_TARGET, ("target",)),
            DetailField("New instructions", ("instructions",), DetailRole.CONTENT),
        ),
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
