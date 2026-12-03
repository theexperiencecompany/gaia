"""Curated matchable fields per trigger — what a subscription condition may test.

Derived from the payload models in app/models/composio_schemas/, verified
against Composio's live triggers API; it is the narrower set we are willing to
match on, and what the agent is shown before it writes a condition.

Every verified payload field is either catalogued or listed in excluded with a
reason: a *nested free-form dict* (a blob like data/task whose inner shape was
not verified upstream) or a *list of objects* (attendees, attachments, authors
— dicts the operator table has no meaning for).

Dotted names (document.id) are supported for one level, and only where the
nested value is itself a typed model.
"""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

from app.constants.triggers import GMAIL_EMAIL_SENT_TRIGGER_NAME, GMAIL_NEW_MESSAGE_TRIGGER_NAME
from app.models.composio_schemas import (
    AsanaTaskCreatedPayload,
    GitHubCommitEventPayload,
    GitHubIssueAddedEventPayload,
    GitHubPullRequestEventPayload,
    GitHubStarAddedEventPayload,
    GmailEmailSentPayload,
    GmailNewMessageEvent,
    GoogleCalendarEventCreatedPayload,
    GoogleCalendarEventStartingSoonPayload,
    GoogleDocsDocumentDeletedPayload,
    GoogleDocsDocumentUpdatedPayload,
    GoogleDocsPageAddedPayload,
    GoogleSheetsNewRowPayload,
    GoogleSheetsNewSheetAddedPayload,
    LinearCommentAddedPayload,
    LinearIssueCreatedPayload,
    LinearIssueUpdatedPayload,
    NotionPageContentUpdatedPayload,
    NotionPageCreatedPayload,
    NotionPagePropertiesUpdatedPayload,
    SlackChannelCreatedPayload,
    SlackReceiveMessagePayload,
    TodoistNewTaskCreatedPayload,
)
from app.models.device_event_schemas import DEVICE_EVENT_PAYLOADS
from app.models.trigger_subscription_models import (
    MatchableField,
    MatchableFieldType,
    MatchableTrigger,
)
from shared.py.device.capabilities import EVENT_CAPABILITIES, EventCapability, JsonScalarType

_NESTED_BLOB = "Free-form nested object; its inner shape is not verified upstream."
_OBJECT_LIST = "List of nested objects; no matching operator applies."

_STRING = MatchableFieldType.STRING
_INTEGER = MatchableFieldType.INTEGER
_NUMBER = MatchableFieldType.NUMBER
_STRING_LIST = MatchableFieldType.STRING_LIST
_BOOLEAN = MatchableFieldType.BOOLEAN


def _f(name: str, type_: MatchableFieldType, description: str, example: str) -> MatchableField:
    return MatchableField(name=name, type=type_, description=description, example=example)


_GMAIL_NEW_MESSAGE = MatchableTrigger(
    payload_model=GmailNewMessageEvent,
    fields=(
        _f("thread_id", _STRING, "Gmail thread the message belongs to", "18c9f0a1b2c3d4e5"),
        _f("message_id", _STRING, "Stable id of this message", "18c9f0a1b2c3d4e6"),
        _f("sender", _STRING, "Sender email address", "alice@acme.com"),
        _f("to", _STRING, "Recipient email address", "you@example.com"),
        _f("subject", _STRING, "Email subject line", "Re: Invoice 4021"),
        _f("message_text", _STRING, "Plain-text body of the message", "Thanks, approved."),
        _f("label_ids", _STRING_LIST, "Gmail labels applied to the message", "INBOX"),
        _f(
            "continues_thread",
            _BOOLEAN,
            "The message joins a thread that already had messages; a cold 'Re:' starts a new one",
            "true",
        ),
        _f("gmail_category", _STRING, "Gmail's inbox tab", "CATEGORY_PERSONAL"),
        _f("has_list_unsubscribe", _BOOLEAN, "Carries a List-Unsubscribe header", "false"),
        _f(
            "bulk_or_auto_submitted",
            _BOOLEAN,
            "Marked bulk or auto-submitted by its headers",
            "false",
        ),
        _f(
            "sender_looks_automated",
            _BOOLEAN,
            "The sender reads as a no-reply or notification address",
            "false",
        ),
    ),
    excluded={
        "id": "Raw Gmail message id; match on message_id, which is the stable one.",
        "message_timestamp": "Provider-formatted string; use the event's arrival time instead.",
        "attachment_list": _OBJECT_LIST,
        "payload": _NESTED_BLOB,
        "preview": _NESTED_BLOB,
    },
)

_GMAIL_EMAIL_SENT = MatchableTrigger(
    payload_model=GmailEmailSentPayload,
    fields=(
        _f("thread_id", _STRING, "Gmail thread the sent message belongs to", "18c9f0a1b2c3d4e5"),
        _f("message_id", _STRING, "Stable id of the sent message", "18c9f0a1b2c3d4e6"),
        _f(
            "recipients",
            _STRING,
            "Every To, Cc and Bcc address, comma-separated",
            "alice@acme.com, bob@acme.com",
        ),
        _f("to", _STRING, "To recipients", "alice@acme.com"),
        _f("subject", _STRING, "Email subject line", "Re: Invoice 4021"),
        _f("message_text", _STRING, "Plain-text body of the sent message", "Approved, thanks."),
    ),
    excluded={
        "sender": "Always the user themselves; it distinguishes nothing.",
        "attachment_list": _OBJECT_LIST,
        "cc": "Covered by recipients, which lists To, Cc and Bcc together.",
        "bcc": "Covered by recipients, which lists To, Cc and Bcc together.",
        "message_timestamp": "Provider-formatted string; use the event's arrival time instead.",
        "payload": _NESTED_BLOB,
    },
)

_LINEAR_EVENT_EXCLUSIONS = MappingProxyType({"data": _NESTED_BLOB})


def _linear(payload_model: type, action_example: str) -> MatchableTrigger:
    """Linear's three triggers share one envelope; only the payload model differs."""
    return MatchableTrigger(
        payload_model=payload_model,
        fields=(
            _f("action", _STRING, "What happened to the resource", action_example),
            _f("type", _STRING, "Linear resource type", "Issue"),
            _f(
                "url", _STRING, "Link to the resource in Linear", "https://linear.app/x/issue/ENG-1"
            ),
        ),
        excluded=dict(_LINEAR_EVENT_EXCLUSIONS),
    )


def _notion(payload_model: type, page_description: str) -> MatchableTrigger:
    """Notion's three triggers share one envelope; only the page semantics differ."""
    return MatchableTrigger(
        payload_model=payload_model,
        fields=(
            _f("page_id", _STRING, page_description, "1f2e3d4c5b6a7890"),
            _f("event_id", _STRING, "Unique id of this webhook event", "evt_01H8X"),
            _f("event_type", _STRING, "Notion webhook event type", "page.created"),
            _f("timestamp", _STRING, "ISO 8601 event timestamp", "2026-08-27T10:15:00Z"),
            _f("workspace_id", _STRING, "Workspace the event came from", "ws_9f8e7d"),
            _f("workspace_name", _STRING, "Workspace name", "Acme HQ"),
        ),
        excluded={"data": _NESTED_BLOB, "authors": _OBJECT_LIST},
    )


def _google_doc(payload_model: type, document_description: str) -> MatchableTrigger:
    """Docs triggers carry a typed GoogleDocsDocument, so one level of dotting stays verified."""
    return MatchableTrigger(
        payload_model=payload_model,
        fields=(
            _f("document.id", _STRING, document_description, "1AbCdEfGhIjKlMnOpQ"),
            _f("document.name", _STRING, "Document title", "Q3 Planning"),
            _f(
                "document.mimeType",
                _STRING,
                "MIME type of the document",
                "application/vnd.google-apps.document",
            ),
            _f("document.createdTime", _STRING, "Creation time, ISO 8601", "2026-08-27T10:15:00Z"),
            _f(
                "document.modifiedTime",
                _STRING,
                "Last modification time, ISO 8601",
                "2026-08-27T11:02:00Z",
            ),
            _f("event_type", _STRING, "Type of document event", "document.updated"),
        ),
        excluded={
            "document.owners": _OBJECT_LIST,
            "document.lastModifyingUser": _NESTED_BLOB,
        },
    )


_DEVICE_FIELD_TYPES: Final[Mapping[JsonScalarType, MatchableFieldType]] = MappingProxyType(
    {"string": _STRING, "integer": _INTEGER, "number": _NUMBER, "boolean": _BOOLEAN}
)

# Format hints shown to the model, by field name; a name two events share and give
# different values (reason) is keyed by the event as well.
_DEVICE_FIELD_EXAMPLES: Final[Mapping[str, str]] = MappingProxyType(
    {
        "package": "com.whatsapp",
        "app_name": "WhatsApp",
        "title": "Alice",
        "text": "Are we still on for 7?",
        "key": "0|com.whatsapp|1|null|10123",
        "sender": "+14155550100",
        "body": "Your package has been delivered",
        "sim_slot": "0",
        "subscription_id": "1",
        "phone_number": "+14155550100",
        "call_state": "ringing",
        "duration_seconds": "42",
        "download_id": "1042",
        "filename": "invoice.pdf",
        "url": "https://example.com/invoice.pdf",
        "status": "successful",
        "level": "15",
        "is_charging": "false",
        "connected": "true",
        "transport": "wifi",
    }
)
_DEVICE_REASON_EXAMPLES: Final[Mapping[str, str]] = MappingProxyType(
    {
        "notification.removed": "click",
        "screen.on": "user_present",
        "download.completed": "insufficient_space",
        "connectivity.changed": "network_lost",
    }
)

# The field that names one event to the user in a skipped-run line; none for an event with no text.
_DEVICE_TITLE_FIELDS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "notification.posted": "title",
        "sms.received": "sender",
        "call.incoming": "phone_number",
        "call.ended": "phone_number",
        "app.foreground": "app_name",
        "download.completed": "filename",
    }
)


def _device_example(event_type: str, field_name: str) -> str:
    if field_name == "reason":
        return _DEVICE_REASON_EXAMPLES[event_type]
    return _DEVICE_FIELD_EXAMPLES[field_name]


def _device_trigger(event: EventCapability) -> MatchableTrigger:
    """Make a phone event's catalog entry from the capability catalog, which owns its fields."""
    return MatchableTrigger(
        payload_model=DEVICE_EVENT_PAYLOADS[event.event_type],
        title_field=_DEVICE_TITLE_FIELDS.get(event.event_type),
        fields=tuple(
            _f(
                spec.name,
                _DEVICE_FIELD_TYPES[spec.field_type],
                spec.description,
                _device_example(event.event_type, spec.name),
            )
            for spec in event.fields
        ),
    )


MATCHABLE_TRIGGERS: Mapping[str, MatchableTrigger] = MappingProxyType(
    {
        **{event.event_type: _device_trigger(event) for event in EVENT_CAPABILITIES.values()},
        # Gmail — the inbox and poll triggers deliver the same payload.
        GMAIL_NEW_MESSAGE_TRIGGER_NAME: _GMAIL_NEW_MESSAGE,
        "gmail_poll_inbox": _GMAIL_NEW_MESSAGE,
        GMAIL_EMAIL_SENT_TRIGGER_NAME: _GMAIL_EMAIL_SENT,
        "calendar_event_created": MatchableTrigger(
            payload_model=GoogleCalendarEventCreatedPayload,
            title_field="summary",
            fields=(
                _f("event_id", _STRING, "Unique id of the event", "7k2m4n6p8q"),
                _f("calendar_id", _STRING, "Calendar the event lives on", "primary"),
                _f("summary", _STRING, "Event title", "Acme kickoff"),
                _f("organizer_email", _STRING, "Organizer's email", "alice@acme.com"),
                _f("organizer_name", _STRING, "Organizer's display name", "Alice Chen"),
                _f("start_time", _STRING, "Start time, ISO 8601", "2026-09-01T15:00:00Z"),
                _f("end_time", _STRING, "End time, ISO 8601", "2026-09-01T16:00:00Z"),
            ),
        ),
        "calendar_event_starting_soon": MatchableTrigger(
            payload_model=GoogleCalendarEventStartingSoonPayload,
            title_field="summary",
            fields=(
                _f("event_id", _STRING, "Unique id of the event", "7k2m4n6p8q"),
                _f("calendar_id", _STRING, "Calendar the event lives on", "primary"),
                _f("summary", _STRING, "Event title", "Acme kickoff"),
                _f("description", _STRING, "Event description", "Agenda in the doc"),
                _f("location", _STRING, "Event location", "Room 4 / Meet"),
                _f("organizer_email", _STRING, "Organizer's email", "alice@acme.com"),
                _f("creator_email", _STRING, "Creator's email", "alice@acme.com"),
                _f("start_time", _STRING, "Start time, ISO 8601", "2026-09-01T15:00:00Z"),
                _f("hangout_link", _STRING, "Google Meet link", "https://meet.google.com/abc-defg"),
                _f(
                    "html_link",
                    _STRING,
                    "Link to the event in Calendar",
                    "https://calendar.google.com/event?eid=x",
                ),
                _f("minutes_until_start", _NUMBER, "Minutes remaining until start", "60"),
                _f(
                    "countdown_window_minutes",
                    _INTEGER,
                    "Reminder window this trigger was registered with",
                    "60",
                ),
            ),
            excluded={
                "attendees": _OBJECT_LIST,
                "start_timestamp": "Epoch duplicate of start_time; match on start_time.",
            },
        ),
        "google_docs_new_document": _google_doc(
            GoogleDocsPageAddedPayload, "Id of the new document"
        ),
        "google_docs_document_updated": _google_doc(
            GoogleDocsDocumentUpdatedPayload, "Id of the updated document"
        ),
        "google_docs_document_deleted": _google_doc(
            GoogleDocsDocumentDeletedPayload, "Id of the deleted document"
        ),
        "google_sheets_new_row": MatchableTrigger(
            payload_model=GoogleSheetsNewRowPayload,
            fields=(
                _f("spreadsheet_id", _STRING, "Spreadsheet the row was added to", "1BxiMVs0XRA5"),
                _f("sheet_name", _STRING, "Sheet tab name", "Responses"),
                _f("row_number", _INTEGER, "1-indexed row number", "42"),
                _f("row_data", _STRING_LIST, "Cell values of the new row", "alice@acme.com"),
                _f(
                    "detected_at",
                    _STRING,
                    "When the row was detected, ISO 8601",
                    "2026-08-27T10:15:00Z",
                ),
            ),
        ),
        "google_sheets_new_sheet": MatchableTrigger(
            payload_model=GoogleSheetsNewSheetAddedPayload,
            title_field="sheet_name",
            fields=(
                _f("spreadsheet_id", _STRING, "Spreadsheet the sheet was added to", "1BxiMVs0XRA5"),
                _f("sheet_name", _STRING, "New sheet tab name", "Q4"),
                _f(
                    "detected_at", _STRING, "When it was detected, ISO 8601", "2026-08-27T10:15:00Z"
                ),
            ),
        ),
        "github_commit_event": MatchableTrigger(
            payload_model=GitHubCommitEventPayload,
            fields=(
                _f("id", _STRING, "Commit SHA", "9f8e7d6c5b4a"),
                _f("author", _STRING, "GitHub username of the author", "octocat"),
                _f("message", _STRING, "Commit message", "fix: handle empty payload"),
                _f("url", _STRING, "Link to the commit", "https://github.com/o/r/commit/9f8e"),
                _f("timestamp", _STRING, "Commit timestamp, ISO 8601", "2026-08-27T10:15:00Z"),
            ),
        ),
        "github_pr_event": MatchableTrigger(
            payload_model=GitHubPullRequestEventPayload,
            title_field="title",
            fields=(
                _f("action", _STRING, "What happened to the PR", "opened"),
                _f("number", _INTEGER, "PR number", "1096"),
                _f("title", _STRING, "PR title", "fix(triggers): sync schemas"),
                _f("description", _STRING, "PR description", "Closes #1090"),
                _f("createdBy", _STRING, "Username who opened the PR", "octocat"),
                _f("createdAt", _STRING, "When the PR was created", "2026-08-27T10:15:00Z"),
                _f("url", _STRING, "Link to the PR", "https://github.com/o/r/pull/1096"),
            ),
        ),
        "github_issue_added": MatchableTrigger(
            payload_model=GitHubIssueAddedEventPayload,
            title_field="title",
            fields=(
                _f("action", _STRING, "What happened to the issue", "opened"),
                _f("issue_id", _INTEGER, "Unique issue id", "2841003911"),
                _f("number", _INTEGER, "Issue number", "1090"),
                _f("title", _STRING, "Issue title", "Trigger drops events"),
                _f("description", _STRING, "Issue description", "Steps to reproduce..."),
                _f("createdBy", _STRING, "Username who opened the issue", "octocat"),
                _f("createdAt", _STRING, "When the issue was created", "2026-08-27T10:15:00Z"),
                _f("url", _STRING, "Link to the issue", "https://github.com/o/r/issues/1090"),
            ),
        ),
        "github_star_added": MatchableTrigger(
            payload_model=GitHubStarAddedEventPayload,
            fields=(
                _f("action", _STRING, "What happened to the star", "created"),
                _f("repository_id", _INTEGER, "Unique repository id", "861234567"),
                _f("repository_name", _STRING, "Repository name", "theexperiencecompany/gaia"),
                _f("repository_url", _STRING, "Link to the repository", "https://github.com/o/r"),
                _f("starred_by", _STRING, "Username who starred", "octocat"),
                _f("starred_at", _STRING, "When the star was added", "2026-08-27T10:15:00Z"),
            ),
        ),
        "linear_issue_created": _linear(LinearIssueCreatedPayload, "create"),
        "linear_issue_updated": _linear(LinearIssueUpdatedPayload, "update"),
        "linear_comment_added": _linear(LinearCommentAddedPayload, "create"),
        "notion_new_page_in_db": _notion(NotionPageCreatedPayload, "Id of the new page"),
        "notion_page_updated": _notion(
            NotionPagePropertiesUpdatedPayload, "Id of the page whose properties changed"
        ),
        "notion_page_content_updated": _notion(
            NotionPageContentUpdatedPayload, "Id of the page whose content changed"
        ),
        "slack_new_message": MatchableTrigger(
            payload_model=SlackReceiveMessagePayload,
            fields=(
                _f("channel", _STRING, "Channel id the message was posted in", "C01ABCDEF"),
                _f("channel_type", _STRING, "Kind of channel", "channel"),
                _f("user", _STRING, "Slack user id who sent it", "U01ABCDEF"),
                _f("text", _STRING, "Message text", "shipped it"),
                _f("team_id", _STRING, "Slack workspace id", "T01ABCDEF"),
                _f("ts", _STRING, "Message timestamp id", "1756291200.000100"),
            ),
            excluded={
                "bot_id": "Present only for bot posts; too sparse to match on reliably.",
                "attachments": _OBJECT_LIST,
                "files": _OBJECT_LIST,
            },
        ),
        "slack_channel_created": MatchableTrigger(
            payload_model=SlackChannelCreatedPayload,
            title_field="name",
            fields=(
                _f("id", _STRING, "New channel id", "C01ABCDEF"),
                _f("name", _STRING, "New channel name", "proj-acme"),
                _f("creator", _STRING, "Slack user id who created it", "U01ABCDEF"),
                _f("created", _INTEGER, "Creation time, unix seconds", "1756291200"),
            ),
        ),
        "todoist_new_task_created": MatchableTrigger(
            payload_model=TodoistNewTaskCreatedPayload,
            fields=(_f("event_type", _STRING, "Type of Todoist event", "item:added"),),
            excluded={"task": _NESTED_BLOB},
        ),
        "asana_task_trigger": MatchableTrigger(
            payload_model=AsanaTaskCreatedPayload,
            fields=(
                _f("task_gid", _STRING, "Gid of the created task", "1201234567890"),
                _f("project_gid", _STRING, "Gid of the project it was added to", "1209876543210"),
                _f("user_gid", _STRING, "Gid of the user who created it", "1205555555555"),
                _f("created_at", _STRING, "Event timestamp, ISO 8601", "2026-08-27T10:15:00Z"),
            ),
        ),
    }
)


def get_matchable_trigger(trigger_name: str) -> MatchableTrigger | None:
    """Return the catalog entry for trigger_name, or None when it is not subscribable."""
    return MATCHABLE_TRIGGERS.get(trigger_name)
