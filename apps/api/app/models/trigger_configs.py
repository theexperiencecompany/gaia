"""
Type-safe trigger configuration models.

This module defines Pydantic models for provider-specific trigger configurations
using a discriminated union pattern for type safety.

To add a new trigger:
1. Create a new config class extending BaseTriggerConfigData
2. Add a literal trigger_name field as the discriminator
3. Add the class to the TriggerConfigData union
"""

from collections.abc import Mapping
from typing import Annotated, Literal, Union

from pydantic import BaseModel, Discriminator, Field, model_validator

# Upper bound for the Gmail polling interval. Allows day-scale intervals (e.g.
# a weekly digest) while staying within a sane range Composio will accept.
MAX_GMAIL_POLL_INTERVAL_MINUTES = 60 * 24 * 30  # 30 days


class BaseTriggerConfigData(BaseModel):
    """Base class for trigger-specific configuration."""


# =============================================================================
# CALENDAR TRIGGERS
# =============================================================================


class CalendarEventCreatedConfig(BaseTriggerConfigData):
    """Config for calendar_event_created trigger."""

    trigger_name: Literal["calendar_event_created"] = "calendar_event_created"
    calendar_ids: list[str] = Field(
        default=["primary"],
        description="Calendar IDs to monitor. Use ['all'] for all calendars.",
    )


class CalendarEventStartingSoonConfig(BaseTriggerConfigData):
    """Config for calendar_event_starting_soon trigger."""

    trigger_name: Literal["calendar_event_starting_soon"] = "calendar_event_starting_soon"
    calendar_ids: list[str] = Field(
        default=["primary"],
        description="Calendar IDs to monitor. Use ['all'] for all calendars.",
    )
    minutes_before_start: int = Field(
        default=10,
        ge=1,
        le=1440,
        description="Minutes before event start to trigger",
    )
    include_all_day: bool = Field(default=False, description="Whether to include all-day events")


# =============================================================================
# GMAIL TRIGGERS
# =============================================================================


class GmailNewMessageConfig(BaseTriggerConfigData):
    """Config for gmail new message trigger."""

    trigger_name: Literal["gmail_new_message"] = "gmail_new_message"
    # Gmail triggers currently have no additional config


class GmailEmailSentConfig(BaseTriggerConfigData):
    """Config for the gmail sent-mail trigger; account-level, so nothing to scope."""

    trigger_name: Literal["gmail_email_sent"] = "gmail_email_sent"


class GmailPollInboxConfig(BaseTriggerConfigData):
    """Config for interval-based Gmail polling.

    Uses GMAIL_NEW_GMAIL_MESSAGE with an interval so Composio polls Gmail
    on a schedule rather than firing on every single incoming email.
    Designed for system workflows that batch-process emails periodically.
    """

    trigger_name: Literal["gmail_poll_inbox"] = "gmail_poll_inbox"
    interval: int = Field(
        default=15,
        ge=1,
        le=MAX_GMAIL_POLL_INTERVAL_MINUTES,
        description="How often Composio polls Gmail, in minutes (up to 30 days).",
    )


# =============================================================================
# GITHUB TRIGGERS
# =============================================================================


class GitHubCommitEventConfig(BaseTriggerConfigData):
    """Config for github_commit_event trigger."""

    trigger_name: Literal["github_commit_event"] = "github_commit_event"
    repos: list[str] = Field(
        default_factory=list,
        description="List of repositories in owner/repo format",
    )


class GitHubPrEventConfig(BaseTriggerConfigData):
    """Config for github_pr_event trigger."""

    trigger_name: Literal["github_pr_event"] = "github_pr_event"
    repos: list[str] = Field(
        default_factory=list,
        description="List of repositories in owner/repo format",
    )


class GitHubStarAddedConfig(BaseTriggerConfigData):
    """Config for github_star_added trigger."""

    trigger_name: Literal["github_star_added"] = "github_star_added"
    repos: list[str] = Field(
        default_factory=list,
        description="List of repositories in owner/repo format",
    )


class GitHubIssueAddedConfig(BaseTriggerConfigData):
    """Config for github_issue_added trigger."""

    trigger_name: Literal["github_issue_added"] = "github_issue_added"
    repos: list[str] = Field(
        default_factory=list,
        description="List of repositories in owner/repo format",
    )


# =============================================================================
# GOOGLE DOCS TRIGGERS
# =============================================================================


class GoogleDocsNewDocumentConfig(BaseTriggerConfigData):
    """Config for google_docs_new_document trigger."""

    trigger_name: Literal["google_docs_new_document"] = "google_docs_new_document"


class GoogleDocsDocumentDeletedConfig(BaseTriggerConfigData):
    """Config for google_docs_document_deleted trigger."""

    trigger_name: Literal["google_docs_document_deleted"] = "google_docs_document_deleted"


class GoogleDocsDocumentUpdatedConfig(BaseTriggerConfigData):
    """Config for google_docs_document_updated trigger."""

    trigger_name: Literal["google_docs_document_updated"] = "google_docs_document_updated"


# =============================================================================
# GOOGLE SHEETS TRIGGERS
# =============================================================================


class GoogleSheetsNewRowConfig(BaseTriggerConfigData):
    """Config for google_sheets_new_row trigger."""

    trigger_name: Literal["google_sheets_new_row"] = "google_sheets_new_row"
    spreadsheet_ids: list[str] = Field(
        default_factory=list,
        description="List of spreadsheet IDs to monitor",
    )
    sheet_names: list[str] = Field(
        default_factory=list,
        description="List of sheet names to monitor (requires spreadsheet_ids)",
    )


class GoogleSheetsNewSheetConfig(BaseTriggerConfigData):
    """Config for google_sheets_new_sheet trigger."""

    trigger_name: Literal["google_sheets_new_sheet"] = "google_sheets_new_sheet"
    spreadsheet_ids: list[str] = Field(
        default_factory=list,
        description="List of spreadsheet IDs to monitor",
    )


# =============================================================================
# LINEAR TRIGGERS
# =============================================================================


class LinearIssueCreatedConfig(BaseTriggerConfigData):
    """Config for linear_issue_created trigger."""

    trigger_name: Literal["linear_issue_created"] = "linear_issue_created"
    team_id: str = Field(
        default="",
        description="Linear team ID to monitor (optional)",
    )


class LinearIssueUpdatedConfig(BaseTriggerConfigData):
    """Config for linear_issue_updated trigger."""

    trigger_name: Literal["linear_issue_updated"] = "linear_issue_updated"
    team_id: str = Field(
        default="",
        description="Linear team ID to monitor (optional)",
    )


class LinearCommentAddedConfig(BaseTriggerConfigData):
    """Config for linear_comment_added trigger."""

    trigger_name: Literal["linear_comment_added"] = "linear_comment_added"
    team_id: str = Field(
        default="",
        description="Linear team ID to monitor (optional)",
    )


# =============================================================================
# NOTION TRIGGERS
# =============================================================================


class NotionNewPageInDbConfig(BaseTriggerConfigData):
    """Config for notion_new_page_in_db trigger."""

    trigger_name: Literal["notion_new_page_in_db"] = "notion_new_page_in_db"
    database_ids: list[str] = Field(
        default_factory=list,
        description="List of Notion database IDs to monitor",
    )


class NotionPageUpdatedConfig(BaseTriggerConfigData):
    """Config for notion_page_updated trigger."""

    trigger_name: Literal["notion_page_updated"] = "notion_page_updated"
    page_ids: list[str] = Field(
        default_factory=list,
        description="List of Notion page IDs to monitor",
    )


class NotionAllPageEventsConfig(BaseTriggerConfigData):
    """Config for the retired notion_all_page_events trigger.

    Kept only so stored workflow documents still deserialize; Composio
    retired the underlying slug and new registrations are rejected.
    """

    trigger_name: Literal["notion_all_page_events"] = "notion_all_page_events"


class NotionPageContentUpdatedConfig(BaseTriggerConfigData):
    """Config for notion_page_content_updated trigger."""

    trigger_name: Literal["notion_page_content_updated"] = "notion_page_content_updated"
    page_ids: list[str] = Field(
        default_factory=list,
        description="List of Notion page IDs to monitor",
    )


# =============================================================================
# SLACK TRIGGERS
# =============================================================================


class SlackNewMessageConfig(BaseTriggerConfigData):
    """Config for slack_new_message trigger."""

    trigger_name: Literal["slack_new_message"] = "slack_new_message"
    channel_ids: list[str] = Field(
        default_factory=list,
        description="List of Slack channel IDs to monitor (optional)",
    )
    exclude_bot_messages: bool = Field(
        default=False,
        description="Exclude bot messages from triggering",
    )
    exclude_direct_messages: bool = Field(
        default=False,
        description="Exclude direct messages from triggering",
    )
    exclude_group_messages: bool = Field(
        default=False,
        description="Exclude group messages from triggering",
    )
    exclude_mpim_messages: bool = Field(
        default=False,
        description="Exclude multi-party direct messages from triggering",
    )
    exclude_thread_replies: bool = Field(
        default=False,
        description="Exclude thread replies from triggering",
    )


class SlackChannelCreatedConfig(BaseTriggerConfigData):
    """Config for slack_channel_created trigger."""

    trigger_name: Literal["slack_channel_created"] = "slack_channel_created"


# =============================================================================
# TODOIST TRIGGERS
# =============================================================================


class TodoistNewTaskCreatedConfig(BaseTriggerConfigData):
    """Config for todoist_new_task_created trigger."""

    trigger_name: Literal["todoist_new_task_created"] = "todoist_new_task_created"


# =============================================================================
# ASANA TRIGGERS
# =============================================================================


class _AsanaProjectKeys(BaseModel):
    """The project keys a stored asana_task_trigger config may carry, the retired one included."""

    project_gid: str | None = None
    project_id: str | None = None


class AsanaTaskTriggerConfig(BaseTriggerConfigData):
    """Config for asana_task_trigger (Composio ASANA_TASK_CREATED)."""

    trigger_name: Literal["asana_task_trigger"] = "asana_task_trigger"
    project_gid: str = Field(
        default="",
        description="Asana GID of the project to monitor",
    )
    workspace_id: str = Field(
        default="",
        description="Legacy field; ignored by the current Composio trigger config",
    )

    @model_validator(mode="before")
    @classmethod
    def _adopt_legacy_project_id(cls, data: object) -> object:
        """Scope a stored config from the retired unscoped trigger by its project_id.

        An empty project_gid is no scope, so the legacy id fills it rather than
        registration failing on it.
        """
        if not isinstance(data, Mapping):
            return data
        keys = _AsanaProjectKeys.model_validate(data)
        if keys.project_gid or not keys.project_id:
            return data
        return {**data, "project_gid": keys.project_id}


# =============================================================================
# DEVICE (ANDROID) TRIGGERS
# =============================================================================


class DeviceNotificationPostedConfig(BaseTriggerConfigData):
    """Config for the notification.posted phone-event trigger."""

    trigger_name: Literal["notification.posted"] = "notification.posted"


class DeviceNotificationRemovedConfig(BaseTriggerConfigData):
    """Config for the notification.removed phone-event trigger."""

    trigger_name: Literal["notification.removed"] = "notification.removed"


class DeviceSmsReceivedConfig(BaseTriggerConfigData):
    """Config for the sms.received phone-event trigger."""

    trigger_name: Literal["sms.received"] = "sms.received"


class DeviceCallIncomingConfig(BaseTriggerConfigData):
    """Config for the call.incoming phone-event trigger."""

    trigger_name: Literal["call.incoming"] = "call.incoming"


class DeviceCallEndedConfig(BaseTriggerConfigData):
    """Config for the call.ended phone-event trigger."""

    trigger_name: Literal["call.ended"] = "call.ended"


class DeviceAppForegroundConfig(BaseTriggerConfigData):
    """Config for the app.foreground phone-event trigger."""

    trigger_name: Literal["app.foreground"] = "app.foreground"


class DeviceScreenOnConfig(BaseTriggerConfigData):
    """Config for the screen.on phone-event trigger."""

    trigger_name: Literal["screen.on"] = "screen.on"


class DeviceScreenOffConfig(BaseTriggerConfigData):
    """Config for the screen.off phone-event trigger."""

    trigger_name: Literal["screen.off"] = "screen.off"


class DeviceDeviceUnlockedConfig(BaseTriggerConfigData):
    """Config for the device.unlocked phone-event trigger."""

    trigger_name: Literal["device.unlocked"] = "device.unlocked"


class DeviceDownloadCompletedConfig(BaseTriggerConfigData):
    """Config for the download.completed phone-event trigger."""

    trigger_name: Literal["download.completed"] = "download.completed"


class DeviceBatteryLowConfig(BaseTriggerConfigData):
    """Config for the battery.low phone-event trigger."""

    trigger_name: Literal["battery.low"] = "battery.low"


class DeviceConnectivityChangedConfig(BaseTriggerConfigData):
    """Config for the connectivity.changed phone-event trigger."""

    trigger_name: Literal["connectivity.changed"] = "connectivity.changed"


# =============================================================================
# DISCRIMINATED UNION - Add new configs here
# =============================================================================

TriggerConfigData = Annotated[
    Union[
        CalendarEventCreatedConfig,
        CalendarEventStartingSoonConfig,
        GmailNewMessageConfig,
        GmailEmailSentConfig,
        GmailPollInboxConfig,
        GitHubCommitEventConfig,
        GitHubPrEventConfig,
        GitHubStarAddedConfig,
        GitHubIssueAddedConfig,
        GoogleDocsNewDocumentConfig,
        GoogleDocsDocumentDeletedConfig,
        GoogleDocsDocumentUpdatedConfig,
        GoogleSheetsNewRowConfig,
        GoogleSheetsNewSheetConfig,
        LinearIssueCreatedConfig,
        LinearIssueUpdatedConfig,
        LinearCommentAddedConfig,
        NotionNewPageInDbConfig,
        NotionPageUpdatedConfig,
        NotionAllPageEventsConfig,
        NotionPageContentUpdatedConfig,
        SlackNewMessageConfig,
        SlackChannelCreatedConfig,
        TodoistNewTaskCreatedConfig,
        AsanaTaskTriggerConfig,
        DeviceNotificationPostedConfig,
        DeviceNotificationRemovedConfig,
        DeviceSmsReceivedConfig,
        DeviceCallIncomingConfig,
        DeviceCallEndedConfig,
        DeviceAppForegroundConfig,
        DeviceScreenOnConfig,
        DeviceScreenOffConfig,
        DeviceDeviceUnlockedConfig,
        DeviceDownloadCompletedConfig,
        DeviceBatteryLowConfig,
        DeviceConnectivityChangedConfig,
    ],
    Discriminator("trigger_name"),
]
