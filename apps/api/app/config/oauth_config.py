"""
OAuth Integration Configuration.

Single source of truth for all OAuth integration configurations in GAIA.
Defines integrations, scopes, display properties, and subagent configurations.
"""

from collections.abc import Callable, Sequence
from functools import update_wrapper
from typing import Generic, TypeVar

from app.agents.prompts.memory_prompts import (
    AGENTMAIL_MEMORY_PROMPT,
    AIRTABLE_MEMORY_PROMPT,
    ASANA_MEMORY_PROMPT,
    CALCOM_MEMORY_PROMPT,
    CALENDAR_MEMORY_PROMPT,
    CALENDLY_MEMORY_PROMPT,
    CLICKUP_MEMORY_PROMPT,
    CONTEXT7_MEMORY_PROMPT,
    DEEPWIKI_MEMORY_PROMPT,
    DROPBOX_MEMORY_PROMPT,
    GITHUB_MEMORY_PROMPT,
    GMAIL_MEMORY_PROMPT,
    GOOGLE_DOCS_MEMORY_PROMPT,
    GOOGLE_DRIVE_MEMORY_PROMPT,
    GOOGLE_MAPS_MEMORY_PROMPT,
    GOOGLE_MEET_MEMORY_PROMPT,
    GOOGLE_SHEETS_MEMORY_PROMPT,
    GOOGLE_TASKS_MEMORY_PROMPT,
    HACKERNEWS_MEMORY_PROMPT,
    HUBSPOT_MEMORY_PROMPT,
    INSTAGRAM_MEMORY_PROMPT,
    JIRA_MEMORY_PROMPT,
    LINEAR_MEMORY_PROMPT,
    LINKEDIN_MEMORY_PROMPT,
    MICROSOFT_TEAMS_MEMORY_PROMPT,
    NOTION_MEMORY_PROMPT,
    OUTLOOK_MEMORY_PROMPT,
    PERPLEXITY_MEMORY_PROMPT,
    POSTHOG_MEMORY_PROMPT,
    REDDIT_MEMORY_PROMPT,
    SKILLS_MEMORY_PROMPT,
    SLACK_MEMORY_PROMPT,
    TODO_MEMORY_PROMPT,
    TODOIST_MEMORY_PROMPT,
    TRELLO_MEMORY_PROMPT,
    TWITTER_MEMORY_PROMPT,
    YELP_MEMORY_PROMPT,
    ZOOM_MEMORY_PROMPT,
)
from app.agents.prompts.subagent_prompts import (
    AGENTMAIL_AGENT_SYSTEM_PROMPT,
    AIRTABLE_AGENT_SYSTEM_PROMPT,
    ASANA_AGENT_SYSTEM_PROMPT,
    CALCOM_AGENT_SYSTEM_PROMPT,
    CALENDAR_AGENT_SYSTEM_PROMPT,
    CALENDLY_AGENT_SYSTEM_PROMPT,
    CLICKUP_AGENT_SYSTEM_PROMPT,
    CONTEXT7_AGENT_SYSTEM_PROMPT,
    DEEPWIKI_AGENT_SYSTEM_PROMPT,
    DROPBOX_AGENT_SYSTEM_PROMPT,
    GITHUB_AGENT_SYSTEM_PROMPT,
    GMAIL_AGENT_SYSTEM_PROMPT,
    GOOGLE_DOCS_AGENT_SYSTEM_PROMPT,
    GOOGLE_DRIVE_AGENT_SYSTEM_PROMPT,
    GOOGLE_MAPS_AGENT_SYSTEM_PROMPT,
    GOOGLE_MEET_AGENT_SYSTEM_PROMPT,
    GOOGLE_SHEETS_AGENT_SYSTEM_PROMPT,
    GOOGLE_TASKS_AGENT_SYSTEM_PROMPT,
    HACKERNEWS_AGENT_SYSTEM_PROMPT,
    HUBSPOT_AGENT_SYSTEM_PROMPT,
    INSTAGRAM_AGENT_SYSTEM_PROMPT,
    JIRA_AGENT_SYSTEM_PROMPT,
    LINEAR_AGENT_SYSTEM_PROMPT,
    LINKEDIN_AGENT_SYSTEM_PROMPT,
    MICROSOFT_TEAMS_AGENT_SYSTEM_PROMPT,
    NOTION_AGENT_SYSTEM_PROMPT,
    OUTLOOK_AGENT_SYSTEM_PROMPT,
    PERPLEXITY_AGENT_SYSTEM_PROMPT,
    POSTHOG_AGENT_SYSTEM_PROMPT,
    REDDIT_AGENT_SYSTEM_PROMPT,
    REMINDER_AGENT_SYSTEM_PROMPT,
    SKILLS_AGENT_SYSTEM_PROMPT,
    SLACK_AGENT_SYSTEM_PROMPT,
    TODO_AGENT_SYSTEM_PROMPT,
    TODOIST_AGENT_SYSTEM_PROMPT,
    TRELLO_AGENT_SYSTEM_PROMPT,
    TWITTER_AGENT_SYSTEM_PROMPT,
    YELP_AGENT_SYSTEM_PROMPT,
    ZOOM_AGENT_SYSTEM_PROMPT,
    mcp_server_system_prompt,
)
from app.config.app_logos import own_logo
from app.config.composio_auth_configs import (
    check_auth_config_ids,
    check_mcp_server_ids,
    composio_mcp_config,
)
from app.config.connector_catalog import CONNECTOR_CATALOG
from app.config.mcp_catalog import MCP_SERVERS, McpServer
from app.config.mcp_directory import MCP_DIRECTORY_SERVERS
from app.config.oauth_content import (
    AGENTMAIL_CONTENT,
    AIRTABLE_CONTENT,
    ASANA_CONTENT,
    CALCOM_CONTENT,
    CALENDLY_CONTENT,
    CLICKUP_CONTENT,
    CONTEXT7_CONTENT,
    DEEPWIKI_CONTENT,
    DROPBOX_CONTENT,
    GITHUB_CONTENT,
    GMAIL_CONTENT,
    GOOGLE_MAPS_CONTENT,
    GOOGLECALENDAR_CONTENT,
    GOOGLEDOCS_CONTENT,
    GOOGLEDRIVE_CONTENT,
    GOOGLEMEET_CONTENT,
    GOOGLESHEETS_CONTENT,
    GOOGLETASKS_CONTENT,
    HACKERNEWS_CONTENT,
    HUBSPOT_CONTENT,
    INSTAGRAM_CONTENT,
    JIRA_CONTENT,
    LINEAR_CONTENT,
    LINKEDIN_CONTENT,
    MICROSOFT_TEAMS_CONTENT,
    NOTION_CONTENT,
    OUTLOOK_CONTENT,
    PERPLEXITY_CONTENT,
    POSTHOG_CONTENT,
    REDDIT_CONTENT,
    REMINDERS_CONTENT,
    SKILLS_CONTENT,
    SLACK_CONTENT,
    TODOIST_CONTENT,
    TODOS_CONTENT,
    TRELLO_CONTENT,
    TWITTER_CONTENT,
    YELP_CONTENT,
    ZOOM_CONTENT,
)
from app.config.settings import settings
from app.constants.hil_destructive_tools import (
    AIRTABLE_DESTRUCTIVE_TOOLS,
    ASANA_DESTRUCTIVE_TOOLS,
    CALCOM_DESTRUCTIVE_TOOLS,
    CALENDLY_DESTRUCTIVE_TOOLS,
    CLICKUP_DESTRUCTIVE_TOOLS,
    DROPBOX_DESTRUCTIVE_TOOLS,
    GITHUB_DESTRUCTIVE_TOOLS,
    GMAIL_DESTRUCTIVE_TOOLS,
    GOOGLE_MAPS_DESTRUCTIVE_TOOLS,
    GOOGLECALENDAR_DESTRUCTIVE_TOOLS,
    GOOGLEDOCS_DESTRUCTIVE_TOOLS,
    GOOGLEDRIVE_DESTRUCTIVE_TOOLS,
    GOOGLEMEET_DESTRUCTIVE_TOOLS,
    GOOGLESHEETS_DESTRUCTIVE_TOOLS,
    GOOGLETASKS_DESTRUCTIVE_TOOLS,
    HUBSPOT_DESTRUCTIVE_TOOLS,
    INSTAGRAM_DESTRUCTIVE_TOOLS,
    JIRA_DESTRUCTIVE_TOOLS,
    LINEAR_DESTRUCTIVE_TOOLS,
    LINKEDIN_DESTRUCTIVE_TOOLS,
    MICROSOFT_TEAMS_DESTRUCTIVE_TOOLS,
    NOTION_DESTRUCTIVE_TOOLS,
    OUTLOOK_DESTRUCTIVE_TOOLS,
    REDDIT_DESTRUCTIVE_TOOLS,
    SLACK_DESTRUCTIVE_TOOLS,
    TODOIST_DESTRUCTIVE_TOOLS,
    TRELLO_DESTRUCTIVE_TOOLS,
    TWITTER_DESTRUCTIVE_TOOLS,
    ZOOM_DESTRUCTIVE_TOOLS,
)
from app.constants.integrations import (
    GOOGLE_FAVICON_DEFAULT_SIZE,
    GOOGLE_FAVICON_URL,
    MANAGED_BY_MCP,
    IntegrationCategory,
)
from app.constants.triggers import (
    GMAIL_EMAIL_SENT_COMPOSIO_SLUG,
    GMAIL_EMAIL_SENT_TRIGGER_NAME,
    GMAIL_NEW_MESSAGE_TRIGGER_NAME,
)
from app.helpers.integration_helpers import normalize_server_url
from app.models.mcp_config import (
    ComposioConfig,
    MCPConfig,
    ProviderMetadataConfig,
    SubAgentConfig,
    ToolMetadataConfig,
    VariableExtraction,
)
from app.models.oauth_models import IntegrationOrigin, OAuthIntegration
from app.models.trigger_config import (
    TriggerConfig,
    TriggerConfigFieldSchema,
    WorkflowTriggerSchema,
)

EMAIL_PLACEHOLDER = "{email}"
REPO_OWNER_DESCRIPTION = "Owner of the repository (username or org)"
REPO_NAME_DESCRIPTION = "Repository name"


# Define all integrations dynamically
def _mcp_server_integration(
    server: McpServer,
    category: IntegrationCategory,
    *,
    requires_auth: bool = True,
    origin: IntegrationOrigin = "code",
) -> OAuthIntegration:
    return OAuthIntegration(
        id=server.id,
        name=server.name,
        description=server.description,
        category=category,
        provider=server.id,
        provider_domain=server.domain,
        managed_by=MANAGED_BY_MCP,
        icon_url=own_logo(server.id)
        or GOOGLE_FAVICON_URL.format(domain=server.domain, size=GOOGLE_FAVICON_DEFAULT_SIZE),
        origin=origin,
        mcp_config=MCPConfig(server_url=server.url, requires_auth=requires_auth),
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name=f"{server.id}_agent",
            tool_space=server.id,
            domain=server.name,
            capabilities=f"searching and reading what is in {server.name}. {server.description}",
            use_cases=f"working with {server.name}",
            system_prompt=mcp_server_system_prompt(server.name, server.description),
        ),
    )


OAUTH_INTEGRATIONS: list[OAuthIntegration] = [
    # Individual Google integrations
    OAuthIntegration(
        id="googlecalendar",
        legacy_ids=["google_calendar"],
        name="Google Calendar",
        category=IntegrationCategory.EMAIL_CALENDAR,
        description="Schedule meetings and manage your calendar events",
        provider="google",
        is_featured=True,
        short_name="calendar",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_exqcpnLvCzGJ",
            toolkit="GOOGLECALENDAR",
            toolkit_version="20260107_00",
        ),
        destructive_tools=GOOGLECALENDAR_DESTRUCTIVE_TOOLS,
        metadata_config=ProviderMetadataConfig(
            tools=[
                ToolMetadataConfig(
                    # The primary calendar's id is the account's email; GET_CURRENT_USER
                    # does not exist at the pinned toolkit version.
                    tool="GOOGLECALENDAR_GET_CALENDAR",
                    variables=[VariableExtraction(name="email", field_path="calendar_data.id")],
                ),
            ],
            label_template=EMAIL_PLACEHOLDER,
        ),
        associated_triggers=[
            TriggerConfig(
                slug="GOOGLECALENDAR_GOOGLE_CALENDAR_EVENT_CREATED_TRIGGER",
                name="Event Created",
                description="Polling trigger that fires when a new calendar event is created.",
                auto_activate=True,
                workflow_trigger_schema=WorkflowTriggerSchema(
                    slug="calendar_event_created",
                    composio_slug="GOOGLECALENDAR_GOOGLE_CALENDAR_EVENT_CREATED_TRIGGER",
                    name="New Calendar Event",
                    description="Trigger when new events are created",
                    config_schema={
                        "calendar_id": TriggerConfigFieldSchema(
                            type="string",
                            default="primary",
                            options_endpoint="/calendar/list",
                            description="Calendar to monitor for new events",
                        ),
                    },
                ),
            ),
            TriggerConfig(
                slug="GOOGLECALENDAR_EVENT_STARTING_SOON_TRIGGER",
                name="Event Starting Soon",
                description="Triggers when a calendar event is starting soon",
                auto_activate=False,
                workflow_trigger_schema=WorkflowTriggerSchema(
                    slug="calendar_event_starting_soon",
                    composio_slug="GOOGLECALENDAR_EVENT_STARTING_SOON_TRIGGER",
                    name="Event Starting Soon",
                    description="Trigger before events start",
                    config_schema={
                        "calendar_id": TriggerConfigFieldSchema(
                            type="string",
                            default="primary",
                            options_endpoint="/calendar/list",
                            description="Calendar to monitor for upcoming events",
                        ),
                        "minutes_before_start": TriggerConfigFieldSchema(
                            type="integer",
                            default=10,
                            min=1,
                            max=1440,
                            description="Trigger when event is within this many minutes from starting",
                        ),
                        "include_all_day": TriggerConfigFieldSchema(
                            type="boolean",
                            default=False,
                            description="Whether to include all-day events",
                        ),
                    },
                ),
            ),
        ],
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="googlecalendar_agent",
            tool_space="googlecalendar",
            domain="calendar and event management",
            capabilities="reading the calendar, finding free time, creating events, scheduling meetings, managing availability, setting event notifications, updating calendar entries, and organizing schedules",
            use_cases="scheduling meetings, managing calendar events, checking availability, or any calendar-related task",
            system_prompt=CALENDAR_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "GOOGLECALENDAR_CUSTOM_GATHER_CONTEXT",
                "GOOGLECALENDAR_CUSTOM_CREATE_EVENT",
                "GOOGLECALENDAR_CUSTOM_FETCH_EVENTS",
                "GOOGLECALENDAR_CUSTOM_FIND_EVENT",
                "GOOGLECALENDAR_CUSTOM_FIND_FREE_TIME",
                "GOOGLECALENDAR_CUSTOM_GET_EVENT",
                "GOOGLECALENDAR_CUSTOM_PATCH_EVENT",
                "GOOGLECALENDAR_CUSTOM_DELETE_EVENT",
                "GOOGLECALENDAR_CUSTOM_LIST_CALENDARS",
            ],
            memory_prompt=CALENDAR_MEMORY_PROMPT,
        ),
        content=GOOGLECALENDAR_CONTENT,
    ),
    OAuthIntegration(
        id="googledocs",
        legacy_ids=["google_docs"],
        name="Google Docs",
        category=IntegrationCategory.FILES_NOTES,
        description="Create, edit, and share documents in your workspace",
        provider="googledocs",
        is_featured=True,
        short_name="docs",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_coVAA1WRsbdK",
            toolkit="GOOGLEDOCS",
            toolkit_version="20260107_00",
        ),
        destructive_tools=GOOGLEDOCS_DESTRUCTIVE_TOOLS,
        associated_triggers=[
            TriggerConfig(
                slug="GOOGLEDOCS_PAGE_ADDED_TRIGGER",
                name="New Document Created",
                description="Triggers when a new Google Doc is created in your workspace.",
                auto_activate=False,
                workflow_trigger_schema=WorkflowTriggerSchema(
                    slug="google_docs_new_document",
                    composio_slug="GOOGLEDOCS_PAGE_ADDED_TRIGGER",
                    name="New Google Doc Created",
                    description="Trigger when a new document is created",
                    config_schema={},
                ),
            ),
            TriggerConfig(
                slug="GOOGLEDOCS_DOCUMENT_DELETED_TRIGGER",
                name="Document Deleted",
                description="Triggers when a Google Doc is deleted in your workspace.",
                auto_activate=False,
                workflow_trigger_schema=WorkflowTriggerSchema(
                    slug="google_docs_document_deleted",
                    composio_slug="GOOGLEDOCS_DOCUMENT_DELETED_TRIGGER",
                    name="Document Deleted",
                    description="Trigger when a document is deleted",
                    config_schema={},
                ),
            ),
            TriggerConfig(
                slug="GOOGLEDOCS_DOCUMENT_UPDATED_TRIGGER",
                name="Document Updated",
                description="Triggers when a Google Doc is updated in your workspace.",
                auto_activate=False,
                workflow_trigger_schema=WorkflowTriggerSchema(
                    slug="google_docs_document_updated",
                    composio_slug="GOOGLEDOCS_DOCUMENT_UPDATED_TRIGGER",
                    name="Document Updated",
                    description="Trigger when a document is updated",
                    config_schema={},
                ),
            ),
        ],
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="googledocs_agent",
            tool_space="googledocs",
            domain="document creation, editing, and collaboration",
            capabilities="reading and searching documents, creating documents, editing content, formatting text, sharing with collaborators, managing document structure, inserting tables and images, and using templates",
            use_cases="creating documents, editing docs, sharing with team members, formatting content, or any Google Docs operation",
            system_prompt=GOOGLE_DOCS_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "GOOGLEDOCS_CUSTOM_GATHER_CONTEXT",
                "GOOGLEDOCS_CREATE_DOCUMENT",
                "GOOGLEDOCS_CREATE_DOCUMENT_MARKDOWN",
                "GOOGLEDOCS_GET_DOCUMENT_BY_ID",
                "GOOGLEDOCS_SEARCH_DOCUMENTS",
                "GOOGLEDOCS_REPLACE_ALL_TEXT",
                "GOOGLEDOCS_UPDATE_DOCUMENT_MARKDOWN",
                "GOOGLEDOCS_COPY_DOCUMENT",
            ],
            memory_prompt=GOOGLE_DOCS_MEMORY_PROMPT,
        ),
        content=GOOGLEDOCS_CONTENT,
    ),
    OAuthIntegration(
        id="googledrive",
        name="Google Drive",
        category=IntegrationCategory.FILES_NOTES,
        description="Search, organize, share, and retrieve your files in Google Drive",
        provider="googledrive",
        is_featured=True,
        short_name="drive",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_BIDZlYnyVjzm",
            toolkit="GOOGLEDRIVE",
            toolkit_version="20260826_00",
        ),
        destructive_tools=GOOGLEDRIVE_DESTRUCTIVE_TOOLS,
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="googledrive_agent",
            tool_space="googledrive",
            domain="file storage, organization, search, sharing, and retrieval",
            capabilities="searching files and folders, creating folders, uploading and downloading files, moving and copying files, sharing with collaborators, exporting Google Workspace documents, and pulling files into other tasks such as email attachments",
            use_cases="finding a file, organizing folders, sharing a file or folder, downloading or exporting a file, attaching a Drive file to an email, or any Google Drive operation",
            system_prompt=GOOGLE_DRIVE_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "GOOGLEDRIVE_FIND_FILE",
                "GOOGLEDRIVE_FIND_FOLDER",
                "GOOGLEDRIVE_GET_FILE_METADATA",
                "GOOGLEDRIVE_CREATE_FOLDER",
                "GOOGLEDRIVE_CREATE_FILE_FROM_TEXT",
                "GOOGLEDRIVE_UPLOAD_FILE",
                "GOOGLEDRIVE_DOWNLOAD_FILE",
                "GOOGLEDRIVE_EXPORT_GOOGLE_WORKSPACE_FILE",
                "GOOGLEDRIVE_MOVE_FILE",
                "GOOGLEDRIVE_COPY_FILE_ADVANCED",
                "GOOGLEDRIVE_CREATE_PERMISSION",
                "GOOGLEDRIVE_TRASH_FILE",
            ],
            memory_prompt=GOOGLE_DRIVE_MEMORY_PROMPT,
        ),
        content=GOOGLEDRIVE_CONTENT,
    ),
    OAuthIntegration(
        id="todos",
        name="Todos",
        category=IntegrationCategory.TASKS,
        description="Manage tasks, projects, and personal productivity with AI assistance",
        provider="todos",
        available=True,
        is_featured=False,
        short_name="todos",
        managed_by="internal",
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="todo_agent",
            tool_space="todos",
            domain="task and productivity management",
            capabilities="creating todos, managing tasks, organizing projects, tracking priorities, setting due dates, using labels, bulk operations, searching tasks, and providing productivity insights",
            use_cases="managing personal todos, organizing tasks by project, tracking deadlines, bulk task operations, or any productivity-related task",
            system_prompt=TODO_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "create_todo",
                "list_todos",
                "update_todo",
                "delete_todo",
                "search_todos",
                "get_today_todos",
                "add_checklist_item",
            ],
            memory_prompt=TODO_MEMORY_PROMPT,
        ),
        content=TODOS_CONTENT,
    ),
    # Internal Reminders System (no OAuth required)
    OAuthIntegration(
        id="reminders",
        name="Reminders",
        category=IntegrationCategory.TASKS,
        description="Schedule time-based reminders with AI assistance",
        provider="reminders",
        available=True,
        is_featured=False,
        short_name="reminders",
        managed_by="internal",
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="reminder_agent",
            # Its tools stay in the general space, so a search finds them without activating it.
            tool_space="general",
            domain="time-based nudges to the user",
            capabilities="creating one-off and recurring reminders, finding, changing and deleting them",
            use_cases="reminding, pinging or alerting the user at a time, on a schedule or after a delay",
            system_prompt=REMINDER_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "create_reminder_tool",
                "list_user_reminders_tool",
                "search_reminders_tool",
                "get_reminder_tool",
                "update_reminder_tool",
                "delete_reminder_tool",
            ],
        ),
        content=REMINDERS_CONTENT,
    ),
    # Internal Skills System (no OAuth required)
    OAuthIntegration(
        id="skills",
        name="Skills",
        category=IntegrationCategory.CAPABILITIES,
        description="Install, create, and manage agent skills from GitHub or inline",
        provider="skills",
        available=True,
        is_featured=False,
        short_name="skills",
        managed_by="internal",
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="skills_agent",
            tool_space="skills",
            domain="agent skill management and configuration",
            capabilities="installing skills from GitHub, creating custom skills inline, updating existing skills, listing installed skills, enabling/disabling skills, uninstalling skills, managing skill scopes and targets",
            use_cases="installing agent skills, creating custom procedures, managing installed skills, or any skill-related task",
            system_prompt=SKILLS_AGENT_SYSTEM_PROMPT,
            use_direct_tools=True,
            disable_retrieve_tools=True,
            auto_bind_tools=[
                "install_skill_from_github",
                "create_skill",
                "save_learned_skill",
                "update_skill",
                "list_installed_skills",
                "manage_skill",
            ],
            memory_prompt=SKILLS_MEMORY_PROMPT,
        ),
        content=SKILLS_CONTENT,
    ),
    OAuthIntegration(
        id="gmail",
        name="Gmail",
        category=IntegrationCategory.EMAIL_CALENDAR,
        description="Manage emails, compose messages, and organize your inbox",
        provider="gmail",
        is_featured=True,
        short_name="gmail",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_svLPDmjcTVMX",
            toolkit="GMAIL",
            toolkit_version="20261105_00",
        ),
        destructive_tools=GMAIL_DESTRUCTIVE_TOOLS,
        associated_triggers=[
            TriggerConfig(
                slug="GMAIL_NEW_GMAIL_MESSAGE",
                name="New Gmail Message",
                description="Triggered when a new Gmail message arrives",
                config={"labelIds": "INBOX", "user_id": "me", "interval": 1},
                auto_activate=True,
                workflow_trigger_schema=WorkflowTriggerSchema(
                    slug=GMAIL_NEW_MESSAGE_TRIGGER_NAME,
                    composio_slug="GMAIL_NEW_GMAIL_MESSAGE",
                    name="New Gmail Message",
                    description="Trigger when a new email arrives",
                    config_schema={},
                ),
            ),
            # The inbox trigger never sees the user's own mail (labelled SENT, not
            # INBOX), so without this a watched thread cannot learn the user replied.
            TriggerConfig(
                slug=GMAIL_EMAIL_SENT_COMPOSIO_SLUG,
                name="Gmail Email Sent",
                description="Triggered when you send an email from Gmail",
                config={"interval": 1},
                auto_activate=True,
                workflow_trigger_schema=WorkflowTriggerSchema(
                    slug=GMAIL_EMAIL_SENT_TRIGGER_NAME,
                    composio_slug=GMAIL_EMAIL_SENT_COMPOSIO_SLUG,
                    name="Email Sent",
                    description="Trigger when you send an email",
                    config_schema={},
                ),
            ),
            TriggerConfig(
                slug="GMAIL_NEW_GMAIL_MESSAGE",
                name="Gmail Poll Inbox",
                description="Polls your Gmail inbox at a set interval to batch-process new emails",
                config={"labelIds": "INBOX", "user_id": "me", "interval": 15},
                auto_activate=False,
                workflow_trigger_schema=WorkflowTriggerSchema(
                    slug="gmail_poll_inbox",
                    composio_slug="GMAIL_NEW_GMAIL_MESSAGE",
                    name="Poll Inbox",
                    description="Polls your inbox every N minutes, ideal for periodic email triage",
                    config_schema={
                        "interval": TriggerConfigFieldSchema(
                            type="integer",
                            default=15,
                            min=1,
                            max=1440,
                            description="How often to poll your inbox, in minutes",
                        )
                    },
                ),
            ),
        ],
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="gmail_agent",
            tool_space="gmail",
            domain="email",
            capabilities="composing emails, sending messages, reading inbox, organizing with labels, managing drafts, handling attachments, searching emails, server-side paginating inbox scans with timeframe shortcuts (today/7d/this_week), and automating email workflows",
            use_cases="any email-related task including sending, reading, organizing, or automating email operations",
            system_prompt=GMAIL_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "GMAIL_CUSTOM_GATHER_CONTEXT",
                "GMAIL_FETCH_MESSAGES",
                "GMAIL_FETCH_THREAD",
                "GMAIL_CREATE_EMAIL_DRAFT",
                "GMAIL_FETCH_MESSAGE_BY_MESSAGE_ID",
                "GMAIL_GET_CONTACT_LIST",
            ],
            extra_initial_tools=["query_json", "grep"],
            exclude_tools=[
                "GMAIL_FETCH_EMAILS",
                "GMAIL_FETCH_MESSAGE_BY_THREAD_ID",
                # Filters need gmail.settings.basic, which the Gmail connection does not grant: 403.
                "GMAIL_CREATE_FILTER",
                "GMAIL_DELETE_FILTER",
                "GMAIL_GET_FILTER",
                "GMAIL_LIST_FILTERS",
            ],
            memory_prompt=GMAIL_MEMORY_PROMPT,
        ),
        metadata_config=ProviderMetadataConfig(
            tools=[
                ToolMetadataConfig(
                    tool="GMAIL_GET_PROFILE",
                    variables=[
                        VariableExtraction(name="email", field_path="emailAddress"),
                    ],
                ),
            ],
            label_template=EMAIL_PLACEHOLDER,
        ),
        content=GMAIL_CONTENT,
    ),
    OAuthIntegration(
        id="notion",
        name="Notion",
        category=IntegrationCategory.FILES_NOTES,
        description="Manage pages, databases, and workspace content",
        provider="notion",
        available=True,
        is_featured=True,
        short_name="notion",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_DR3IWp9-Kezl",
            toolkit="NOTION",
            toolkit_version="20260225_01",
        ),
        destructive_tools=NOTION_DESTRUCTIVE_TOOLS,
        associated_triggers=[
            TriggerConfig(
                slug="NOTION_PAGE_CREATED",
                name="New Page in Database",
                description="Triggers when a new page is created in a Notion data source or under a parent page.",
                auto_activate=False,
                workflow_trigger_schema=WorkflowTriggerSchema(
                    slug="notion_new_page_in_db",
                    composio_slug="NOTION_PAGE_CREATED",
                    name="New Page in Database",
                    description="Trigger when a page is added to a specific database",
                    config_schema={
                        "database_id": TriggerConfigFieldSchema(
                            type="string",
                            default="",
                            description="The ID of the Notion database to monitor",
                        ),
                    },
                ),
            ),
            TriggerConfig(
                slug="NOTION_PAGE_PROPERTIES_UPDATED",
                name="Page Updated",
                description="Triggers when the properties of a specified Notion page are updated.",
                auto_activate=False,
                workflow_trigger_schema=WorkflowTriggerSchema(
                    slug="notion_page_updated",
                    composio_slug="NOTION_PAGE_PROPERTIES_UPDATED",
                    name="Page Updated",
                    description="Trigger when a specific page is updated",
                    config_schema={
                        "page_id": TriggerConfigFieldSchema(
                            type="string",
                            default="",
                            description="The ID of the Notion page to monitor",
                        ),
                    },
                ),
            ),
            TriggerConfig(
                slug="NOTION_PAGE_CONTENT_UPDATED",
                name="Page Content Updated",
                description="Triggers when the body content of a specified Notion page is updated.",
                auto_activate=False,
                workflow_trigger_schema=WorkflowTriggerSchema(
                    slug="notion_page_content_updated",
                    composio_slug="NOTION_PAGE_CONTENT_UPDATED",
                    name="Page Content Updated",
                    description="Trigger when a page's content is updated",
                    config_schema={
                        "page_id": TriggerConfigFieldSchema(
                            type="string",
                            default="",
                            description="The ID of the Notion page to monitor (empty for all pages)",
                        ),
                    },
                ),
            ),
        ],
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="notion_agent",
            tool_space="notion",
            domain="workspace and knowledge management",
            capabilities="creating pages, building databases, updating content, organizing workspaces, managing properties, searching content, and structuring knowledge bases",
            use_cases="creating pages, managing databases, organizing knowledge, or any Notion workspace operation",
            system_prompt=NOTION_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "NOTION_CUSTOM_GATHER_CONTEXT",
                "NOTION_FETCH_DATA",
                "NOTION_CREATE_NOTION_PAGE",
                "NOTION_FETCH_PAGE_AS_MARKDOWN",
                "NOTION_INSERT_MARKDOWN",
                "NOTION_UPDATE_PAGE",
                "NOTION_FETCH_DATABASE",
                "NOTION_QUERY_DATABASE_WITH_FILTER",
            ],
            memory_prompt=NOTION_MEMORY_PROMPT,
        ),
        metadata_config=ProviderMetadataConfig(
            tools=[
                ToolMetadataConfig(
                    tool="NOTION_GET_ABOUT_ME",
                    variables=[
                        VariableExtraction(name="user_id", field_path="id"),
                        VariableExtraction(name="workspace_id", field_path="bot.workspace_id"),
                        VariableExtraction(name="workspace_name", field_path="bot.workspace_name"),
                    ],
                ),
            ],
            label_template="{workspace_name}",
        ),
        content=NOTION_CONTENT,
    ),
    OAuthIntegration(
        id="twitter",
        name="Twitter",
        category=IntegrationCategory.SOCIAL,
        description="Post tweets, read timelines, and manage your account",
        provider="twitter",
        available=True,
        short_name="twitter",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_vloH3fnhIeUa",
            toolkit="TWITTER",
            toolkit_version="20260130_00",
        ),
        destructive_tools=TWITTER_DESTRUCTIVE_TOOLS,
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="twitter_agent",
            tool_space="twitter",
            domain="social media",
            capabilities="reading and searching tweets, posting tweets, creating threads, replying to posts, liking content, retweeting, following users, analyzing engagement metrics, and managing Twitter presence",
            use_cases="posting tweets, engaging with content, managing followers, or analyzing Twitter activity",
            system_prompt=TWITTER_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "TWITTER_CUSTOM_GATHER_CONTEXT",
                "TWITTER_CREATION_OF_A_POST",
                "TWITTER_RECENT_SEARCH",
                "TWITTER_USER_LOOKUP_BY_USERNAME",
                "TWITTER_USER_HOME_TIMELINE_BY_USER_ID",
                "TWITTER_FOLLOW_USER",
                "TWITTER_LIST_POST_LIKERS",
                "TWITTER_USER_LOOKUP_ME",
            ],
            memory_prompt=TWITTER_MEMORY_PROMPT,
        ),
        metadata_config=ProviderMetadataConfig(
            tools=[
                ToolMetadataConfig(
                    tool="TWITTER_USER_LOOKUP_ME",
                    variables=[
                        VariableExtraction(name="username", field_path="data.username"),
                        VariableExtraction(name="user_id", field_path="data.id"),
                    ],
                ),
            ],
            label_template="@{username}",
        ),
        content=TWITTER_CONTENT,
    ),
    OAuthIntegration(
        id="googlesheets",
        name="Google Sheets",
        category=IntegrationCategory.FILES_NOTES,
        description="Create, read, and update spreadsheets",
        provider="googlesheets",
        available=True,
        short_name="sheets",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_18I3fRfWyXDu",
            toolkit="GOOGLESHEETS",
            toolkit_version="20260107_00",
        ),
        destructive_tools=GOOGLESHEETS_DESTRUCTIVE_TOOLS,
        associated_triggers=[
            TriggerConfig(
                slug="GOOGLESHEETS_NEW_ROWS_TRIGGER",
                name="New Rows in Sheet",
                description="Triggered when new rows are added to a specific Google Sheet.",
                auto_activate=False,
                workflow_trigger_schema=WorkflowTriggerSchema(
                    slug="google_sheets_new_row",
                    composio_slug="GOOGLESHEETS_NEW_ROWS_TRIGGER",
                    name="New Row Added",
                    description="Trigger when a new row is added",
                    config_schema={
                        "spreadsheet_ids": TriggerConfigFieldSchema(
                            type="string",
                            default="",
                            description="Comma-separated spreadsheet IDs to monitor (empty for all)",
                        ),
                        "sheet_names": TriggerConfigFieldSchema(
                            type="string",
                            description="Comma-separated sheet names (empty for all sheets)",
                            default="",
                        ),
                    },
                ),
            ),
            TriggerConfig(
                slug="GOOGLESHEETS_NEW_SHEET_ADDED_TRIGGER",
                name="New Sheet Added",
                description="Triggered when a new sheet/tab is created in a Google Spreadsheet.",
                auto_activate=False,
                workflow_trigger_schema=WorkflowTriggerSchema(
                    slug="google_sheets_new_sheet",
                    composio_slug="GOOGLESHEETS_NEW_SHEET_ADDED_TRIGGER",
                    name="New Spreadsheet",
                    description="Trigger when a new sheet is added",
                    config_schema={
                        "spreadsheet_ids": TriggerConfigFieldSchema(
                            type="string",
                            default="",
                            description="Comma-separated spreadsheet IDs to monitor",
                        ),
                    },
                ),
            ),
        ],
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="google_sheets_agent",
            tool_space="googlesheets",
            domain="spreadsheet management and data analysis",
            capabilities="reading spreadsheets, creating spreadsheets, updating data, managing formulas, organizing sheets, analyzing data, and building collaborative workbooks",
            use_cases="spreadsheet management, data analysis, formula creation, or any Google Sheets operation",
            system_prompt=GOOGLE_SHEETS_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "GOOGLESHEETS_CUSTOM_GATHER_CONTEXT",
                "GOOGLESHEETS_VALUES_GET",
                "GOOGLESHEETS_SPREADSHEETS_VALUES_APPEND",
                "GOOGLESHEETS_BATCH_GET",
                "GOOGLESHEETS_SEARCH_SPREADSHEETS",
                "GOOGLESHEETS_GET_SHEET_NAMES",
                "GOOGLESHEETS_GET_SPREADSHEET_INFO",
                "GOOGLESHEETS_EXECUTE_SQL",
            ],
            memory_prompt=GOOGLE_SHEETS_MEMORY_PROMPT,
        ),
        content=GOOGLESHEETS_CONTENT,
    ),
    OAuthIntegration(
        id="linkedin",
        name="LinkedIn",
        category=IntegrationCategory.SOCIAL,
        description="Share posts and engage with your professional network",
        provider="linkedin",
        available=True,
        short_name="linkedin",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_GMeJBELf3z_m",
            toolkit="LINKEDIN",
            toolkit_version="20260225_00",
        ),
        destructive_tools=LINKEDIN_DESTRUCTIVE_TOOLS,
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="linkedin_agent",
            tool_space="linkedin",
            domain="professional networking",
            capabilities="reading posts and comments, creating professional posts with images/documents/articles, managing connections, engaging with content through comments and reactions, networking outreach, and building professional presence",
            use_cases="posting professional content with rich media, commenting on posts, reacting to content, sharing articles, or any LinkedIn career-related activity",
            system_prompt=LINKEDIN_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "LINKEDIN_CUSTOM_GATHER_CONTEXT",
                "LINKEDIN_CUSTOM_CREATE_POST",
                "LINKEDIN_CUSTOM_ADD_COMMENT",
                "LINKEDIN_CUSTOM_GET_POST_COMMENTS",
                "LINKEDIN_CUSTOM_REACT_TO_POST",
                "LINKEDIN_CUSTOM_GET_POST_REACTIONS",
                "LINKEDIN_GET_MY_INFO",
                "LINKEDIN_GET_COMPANY_INFO",
            ],
            memory_prompt=LINKEDIN_MEMORY_PROMPT,
        ),
        content=LINKEDIN_CONTENT,
    ),
    OAuthIntegration(
        id="github",
        name="GitHub",
        category=IntegrationCategory.DEVELOPER,
        is_featured=True,
        description="Manage repositories, issues, pull requests, and automate your development workflow",
        provider="github",
        provider_domain="github.com",
        available=True,
        short_name="github",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_y2VK4j0ATiZo",
            toolkit="GITHUB",
            toolkit_version="20260107_00",
        ),
        destructive_tools=GITHUB_DESTRUCTIVE_TOOLS,
        associated_triggers=[
            TriggerConfig(
                slug="GITHUB_COMMIT_EVENT",
                name="Commit Event",
                description="Triggered when a new commit is pushed to a repository.",
                auto_activate=False,
                workflow_trigger_schema=WorkflowTriggerSchema(
                    slug="github_commit_event",
                    composio_slug="GITHUB_COMMIT_EVENT",
                    name="New Commit",
                    description="Trigger on new commits to a repository",
                    config_schema={
                        "owner": TriggerConfigFieldSchema(
                            type="string",
                            default="",
                            description=REPO_OWNER_DESCRIPTION,
                        ),
                        "repo": TriggerConfigFieldSchema(
                            type="string",
                            default="",
                            description=REPO_NAME_DESCRIPTION,
                        ),
                    },
                ),
            ),
            TriggerConfig(
                slug="GITHUB_PULL_REQUEST_EVENT",
                name="Pull Request Event",
                description="Triggered when a pull request is opened, closed, or synchronized.",
                auto_activate=False,
                workflow_trigger_schema=WorkflowTriggerSchema(
                    slug="github_pr_event",
                    composio_slug="GITHUB_PULL_REQUEST_EVENT",
                    name="Pull Request Updates",
                    description="Trigger on PR open, close, or sync",
                    config_schema={
                        "owner": TriggerConfigFieldSchema(
                            type="string",
                            default="",
                            description=REPO_OWNER_DESCRIPTION,
                        ),
                        "repo": TriggerConfigFieldSchema(
                            type="string",
                            default="",
                            description=REPO_NAME_DESCRIPTION,
                        ),
                    },
                ),
            ),
            TriggerConfig(
                slug="GITHUB_STAR_ADDED_EVENT",
                name="Star Added",
                description="Triggered when a new star is added to the repository.",
                auto_activate=False,
                workflow_trigger_schema=WorkflowTriggerSchema(
                    slug="github_star_added",
                    composio_slug="GITHUB_STAR_ADDED_EVENT",
                    name="New Repository Star",
                    description="Trigger when someone stars the repository",
                    config_schema={
                        "owner": TriggerConfigFieldSchema(
                            type="string",
                            default="",
                            description=REPO_OWNER_DESCRIPTION,
                        ),
                        "repo": TriggerConfigFieldSchema(
                            type="string",
                            default="",
                            description=REPO_NAME_DESCRIPTION,
                        ),
                    },
                ),
            ),
            TriggerConfig(
                slug="GITHUB_ISSUE_ADDED_EVENT",
                name="Issue Added",
                description="Triggered when a new issue is added to the repository.",
                auto_activate=False,
                workflow_trigger_schema=WorkflowTriggerSchema(
                    slug="github_issue_added",
                    composio_slug="GITHUB_ISSUE_ADDED_EVENT",
                    name="New Issue Created",
                    description="Trigger when a new issue is created",
                    config_schema={
                        "owner": TriggerConfigFieldSchema(
                            type="string",
                            default="",
                            description=REPO_OWNER_DESCRIPTION,
                        ),
                        "repo": TriggerConfigFieldSchema(
                            type="string",
                            default="",
                            description=REPO_NAME_DESCRIPTION,
                        ),
                    },
                ),
            ),
        ],
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="github_agent",
            tool_space="github",
            domain="code repository and development workflow",
            capabilities="reading repositories, issues and pull requests, managing repositories, creating issues, handling pull requests, managing branches, reviewing code, managing collaborators, and automating development workflows",
            use_cases="repository management, issue tracking, pull requests, code review, or any GitHub development task",
            system_prompt=GITHUB_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "GITHUB_CUSTOM_GATHER_CONTEXT",
                "GITHUB_CREATE_AN_ISSUE",
                "GITHUB_LIST_REPOSITORY_ISSUES",
                "GITHUB_CREATE_A_PULL_REQUEST",
                "GITHUB_LIST_PULL_REQUESTS",
                "GITHUB_LIST_REPOSITORIES_FOR_THE_AUTHENTICATED_USER",
                "GITHUB_LIST_BRANCHES",
                "GITHUB_GET_THE_AUTHENTICATED_USER",
            ],
            memory_prompt=GITHUB_MEMORY_PROMPT,
        ),
        metadata_config=ProviderMetadataConfig(
            tools=[
                ToolMetadataConfig(
                    tool="GITHUB_GET_THE_AUTHENTICATED_USER",
                    variables=[
                        VariableExtraction(name="username", field_path="login"),
                    ],
                ),
            ],
            label_template="{username}",
        ),
        content=GITHUB_CONTENT,
    ),
    OAuthIntegration(
        id="reddit",
        name="Reddit",
        category=IntegrationCategory.SOCIAL,
        description="Post content, manage comments, and engage with communities on Reddit",
        provider="reddit",
        available=True,
        short_name="reddit",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_7-hfiMVLhcDN",
            toolkit="REDDIT",
            toolkit_version="20260107_00",
        ),
        destructive_tools=REDDIT_DESTRUCTIVE_TOOLS,
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="reddit_agent",
            tool_space="reddit",
            domain="community engagement and content sharing",
            capabilities="posting content, commenting on posts, managing subreddits, searching communities, voting on content, and engaging with Reddit communities",
            use_cases="posting to Reddit, engaging with communities, managing subreddit content, or analyzing Reddit activity",
            system_prompt=REDDIT_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "REDDIT_CUSTOM_GATHER_CONTEXT",
                "REDDIT_CREATE_REDDIT_POST",
                "REDDIT_POST_REDDIT_COMMENT",
                "REDDIT_SEARCH_ACROSS_SUBREDDITS",
                "REDDIT_RETRIEVE_REDDIT_POST",
                "REDDIT_RETRIEVE_POST_COMMENTS",
                "REDDIT_EDIT_REDDIT_COMMENT_OR_POST",
                "REDDIT_GET_USER_FLAIR",
            ],
            memory_prompt=REDDIT_MEMORY_PROMPT,
        ),
        content=REDDIT_CONTENT,
    ),
    OAuthIntegration(
        id="airtable",
        name="Airtable",
        category=IntegrationCategory.FILES_NOTES,
        description="Create and manage bases, tables, and records with AI-powered automation",
        provider="airtable",
        available=True,
        short_name="airtable",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_QPtQsXnIYm4C",
            toolkit="AIRTABLE",
            toolkit_version="20260130_00",
        ),
        destructive_tools=AIRTABLE_DESTRUCTIVE_TOOLS,
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="airtable_agent",
            tool_space="airtable",
            domain="database and workflow management",
            capabilities="reading records, creating bases, managing tables, updating records, organizing data, building automations, and structuring collaborative databases",
            use_cases="managing Airtable bases, organizing data, creating records, or building database workflows",
            system_prompt=AIRTABLE_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "AIRTABLE_CUSTOM_GATHER_CONTEXT",
                "AIRTABLE_LIST_BASES",
                "AIRTABLE_GET_BASE_SCHEMA",
                "AIRTABLE_CREATE_RECORDS",
                "AIRTABLE_LIST_RECORDS",
                "AIRTABLE_GET_RECORD",
                "AIRTABLE_UPDATE_RECORD",
                "AIRTABLE_UPDATE_MULTIPLE_RECORDS",
            ],
            memory_prompt=AIRTABLE_MEMORY_PROMPT,
        ),
        content=AIRTABLE_CONTENT,
    ),
    OAuthIntegration(
        id="linear",
        name="Linear",
        category=IntegrationCategory.TASKS,
        description="Manage issues, projects, and track development progress with AI assistance",
        provider="linear",
        available=True,
        short_name="linear",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_mnrcEhhTXPVS",
            toolkit="LINEAR",
            toolkit_version="20260107_00",
        ),
        destructive_tools=LINEAR_DESTRUCTIVE_TOOLS,
        associated_triggers=[
            TriggerConfig(
                slug="LINEAR_ISSUE_CREATED_TRIGGER",
                name="Issue Created",
                description="Triggered when a new issue is created in Linear.",
                auto_activate=False,
                workflow_trigger_schema=WorkflowTriggerSchema(
                    slug="linear_issue_created",
                    composio_slug="LINEAR_ISSUE_CREATED_TRIGGER",
                    name="New Linear Issue",
                    description="Trigger when a new issue is created",
                    config_schema={
                        "team_id": TriggerConfigFieldSchema(
                            type="string",
                            default="",
                            description="ID of the team to filter issues by",
                        ),
                    },
                ),
            ),
            TriggerConfig(
                slug="LINEAR_ISSUE_UPDATED_TRIGGER",
                name="Issue Updated",
                description="Triggered when an issue is updated in Linear.",
                auto_activate=False,
                workflow_trigger_schema=WorkflowTriggerSchema(
                    slug="linear_issue_updated",
                    composio_slug="LINEAR_ISSUE_UPDATED_TRIGGER",
                    name="Updated Linear Issue",
                    description="Trigger when an issue is updated",
                    config_schema={
                        "team_id": TriggerConfigFieldSchema(
                            type="string",
                            default="",
                            description="ID of the team to filter issues by",
                        ),
                    },
                ),
            ),
            TriggerConfig(
                slug="LINEAR_COMMENT_EVENT_TRIGGER",
                name="Comment Received",
                description="Triggered when a new comment is posted on an issue.",
                auto_activate=False,
                workflow_trigger_schema=WorkflowTriggerSchema(
                    slug="linear_comment_added",
                    composio_slug="LINEAR_COMMENT_EVENT_TRIGGER",
                    name="New Comment",
                    description="Trigger when a comment is added",
                    config_schema={
                        "team_id": TriggerConfigFieldSchema(
                            type="string",
                            default="",
                            description="ID of the team to filter comments by",
                        ),
                    },
                ),
            ),
        ],
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="linear_agent",
            tool_space="linear",
            domain="issue tracking and project management",
            capabilities="reading and searching issues, creating issues, managing projects, tracking progress, assigning tasks, organizing sprints, and automating development workflows",
            use_cases="issue management, project tracking, sprint planning, or any Linear development workflow task",
            system_prompt=LINEAR_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "LINEAR_CUSTOM_GATHER_CONTEXT",
                "LINEAR_CREATE_LINEAR_ISSUE",
                "LINEAR_LIST_LINEAR_ISSUES",
                "LINEAR_UPDATE_ISSUE",
                "LINEAR_GET_LINEAR_ISSUE",
                "LINEAR_GET_ALL_LINEAR_TEAMS",
                "LINEAR_CREATE_LINEAR_COMMENT",
                "LINEAR_GET_CURRENT_USER",
            ],
            memory_prompt=LINEAR_MEMORY_PROMPT,
        ),
        metadata_config=ProviderMetadataConfig(
            tools=[
                ToolMetadataConfig(
                    tool="LINEAR_GET_CURRENT_USER",
                    variables=[
                        VariableExtraction(name="user_id", field_path="user.id"),
                        VariableExtraction(name="username", field_path="user.displayName"),
                        VariableExtraction(name="email", field_path="user.email"),
                    ],
                ),
            ],
            label_template=EMAIL_PLACEHOLDER,
        ),
        content=LINEAR_CONTENT,
    ),
    OAuthIntegration(
        id="slack",
        name="Slack",
        category=IntegrationCategory.COMMUNICATION,
        description="Send messages, manage channels, and automate team communication",
        provider="slack",
        available=True,
        is_featured=True,
        short_name="slack",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_acm0K6K_kWxY",
            toolkit="SLACK",
            toolkit_version="20260204_00",
        ),
        destructive_tools=SLACK_DESTRUCTIVE_TOOLS,
        associated_triggers=[
            TriggerConfig(
                slug="SLACK_RECEIVE_MESSAGE",
                name="New Message",
                description="Triggered when messages are posted in Slack",
                auto_activate=False,
                workflow_trigger_schema=WorkflowTriggerSchema(
                    slug="slack_new_message",
                    composio_slug="SLACK_RECEIVE_MESSAGE",
                    name="New Slack Message",
                    description="Trigger on new Slack messages with optional filtering",
                    config_schema={
                        "channel_ids": TriggerConfigFieldSchema(
                            type="string",
                            description="Channel IDs to monitor (leave empty for all channels)",
                            default="",
                        ),
                        "exclude_bot_messages": TriggerConfigFieldSchema(
                            type="boolean",
                            description="Exclude messages from bots",
                            default=False,
                        ),
                        "exclude_direct_messages": TriggerConfigFieldSchema(
                            type="boolean",
                            description="Exclude 1:1 direct messages",
                            default=False,
                        ),
                        "exclude_group_messages": TriggerConfigFieldSchema(
                            type="boolean",
                            description="Exclude private group messages",
                            default=False,
                        ),
                        "exclude_mpim_messages": TriggerConfigFieldSchema(
                            type="boolean",
                            description="Exclude multi-person direct messages",
                            default=False,
                        ),
                        "exclude_thread_replies": TriggerConfigFieldSchema(
                            type="boolean",
                            description="Exclude replies in threads",
                            default=False,
                        ),
                    },
                ),
            ),
            TriggerConfig(
                slug="SLACK_CHANNEL_CREATED",
                name="Channel Created",
                description="Triggered when a new channel is created",
                auto_activate=False,
                workflow_trigger_schema=WorkflowTriggerSchema(
                    slug="slack_channel_created",
                    composio_slug="SLACK_CHANNEL_CREATED",
                    name="New Slack Channel",
                    description="Trigger when a channel is created",
                    config_schema={},
                ),
            ),
        ],
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="slack_agent",
            tool_space="slack",
            domain="team communication and collaboration",
            capabilities="reading and searching messages, sending messages, managing channels, organizing conversations, sharing files, setting reminders, and automating team communication workflows",
            use_cases="sending Slack messages, managing channels, team communication, or automating workspace workflows",
            system_prompt=SLACK_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "SLACK_CUSTOM_GATHER_CONTEXT",
                "SLACK_SEND_MESSAGE",
                "SLACK_FETCH_CONVERSATION_HISTORY",
                "SLACK_SEARCH_MESSAGES",
                "SLACK_FIND_CHANNELS",
                "SLACK_FIND_USERS",
                "SLACK_FETCH_MESSAGE_THREAD_FROM_A_CONVERSATION",
                "SLACK_OPEN_DM",
            ],
            memory_prompt=SLACK_MEMORY_PROMPT,
        ),
        metadata_config=ProviderMetadataConfig(
            tools=[
                ToolMetadataConfig(
                    tool="SLACK_TEST_AUTH",
                    variables=[
                        VariableExtraction(name="user_id", field_path="user_id"),
                        VariableExtraction(name="username", field_path="user"),
                        VariableExtraction(name="team_id", field_path="team_id"),
                        VariableExtraction(name="team_name", field_path="team"),
                    ],
                ),
            ],
            label_template="{username} @ {team_name}",
        ),
        content=SLACK_CONTENT,
    ),
    OAuthIntegration(
        id="hubspot",
        name="HubSpot",
        category=IntegrationCategory.SALES,
        description="Manage CRM contacts, deals, and automate sales and marketing workflows",
        provider="hubspot",
        available=True,
        short_name="hubspot",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_rcnwYp1PRCVr",
            toolkit="HUBSPOT",
            toolkit_version="20260107_00",
        ),
        destructive_tools=HUBSPOT_DESTRUCTIVE_TOOLS,
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="hubspot_agent",
            tool_space="hubspot",
            domain="CRM and sales automation",
            capabilities="reading contacts, companies and deals, managing contacts, tracking deals, organizing pipelines, automating marketing, managing customer relationships, and analyzing sales data",
            use_cases="CRM management, sales tracking, contact organization, or marketing automation tasks",
            system_prompt=HUBSPOT_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "HUBSPOT_CUSTOM_GATHER_CONTEXT",
                "HUBSPOT_CREATE_CONTACT",
                "HUBSPOT_LIST_CONTACTS",
                "HUBSPOT_UPDATE_CONTACT",
                "HUBSPOT_SEARCH_CONTACTS_BY_CRITERIA",
                "HUBSPOT_CREATE_DEAL",
                "HUBSPOT_LIST_DEALS",
                "HUBSPOT_UPDATE_DEAL",
            ],
            memory_prompt=HUBSPOT_MEMORY_PROMPT,
        ),
        content=HUBSPOT_CONTENT,
    ),
    OAuthIntegration(
        id="googletasks",
        name="Google Tasks",
        category=IntegrationCategory.TASKS,
        description="Create, manage, and organize your tasks and to-do lists",
        provider="googletasks",
        available=True,
        short_name="tasks",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_xPSnVjKyHCDb",
            toolkit="GOOGLETASKS",
            toolkit_version="20260107_00",
        ),
        destructive_tools=GOOGLETASKS_DESTRUCTIVE_TOOLS,
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="google_tasks_agent",
            tool_space="googletasks",
            domain="task and to-do list management",
            capabilities="reading tasks, creating tasks, organizing to-do lists, managing task lists, setting due dates, marking tasks complete, and organizing personal productivity",
            use_cases="managing tasks, organizing to-do lists, tracking personal productivity, or any Google Tasks operation",
            system_prompt=GOOGLE_TASKS_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "GOOGLETASKS_CUSTOM_GATHER_CONTEXT",
                "GOOGLETASKS_LIST_TASK_LISTS",
                "GOOGLETASKS_LIST_TASKS",
                "GOOGLETASKS_INSERT_TASK",
                "GOOGLETASKS_UPDATE_TASK",
                "GOOGLETASKS_GET_TASK",
                "GOOGLETASKS_CREATE_TASK_LIST",
                "GOOGLETASKS_MOVE_TASK",
            ],
            memory_prompt=GOOGLE_TASKS_MEMORY_PROMPT,
        ),
        content=GOOGLETASKS_CONTENT,
    ),
    OAuthIntegration(
        id="todoist",
        name="Todoist",
        category=IntegrationCategory.TASKS,
        description="Manage tasks, projects, and productivity workflows with advanced task management",
        provider="todoist",
        available=True,
        short_name="todoist",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_TOjltL3O2kEB",
            toolkit="TODOIST",
            toolkit_version="20260227_00",
        ),
        destructive_tools=TODOIST_DESTRUCTIVE_TOOLS,
        associated_triggers=[
            TriggerConfig(
                slug="TODOIST_NEW_TASK_CREATED",
                name="New Task Created",
                description="Trigger when a new task is added to Todoist.",
                auto_activate=False,
                workflow_trigger_schema=WorkflowTriggerSchema(
                    slug="todoist_new_task_created",
                    composio_slug="TODOIST_NEW_TASK_CREATED",
                    name="New Task Created",
                    description="Trigger when a new task is added to Todoist.",
                    config_schema={},
                ),
            ),
        ],
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="todoist_agent",
            tool_space="todoist",
            domain="task and project management",
            capabilities="reading tasks, creating tasks, organizing projects, setting priorities, managing labels, tracking productivity, and building task workflows",
            use_cases="task management, project organization, productivity tracking, or any Todoist operation",
            system_prompt=TODOIST_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "TODOIST_CUSTOM_GATHER_CONTEXT",
                "TODOIST_CREATE_TASK",
                "TODOIST_GET_ALL_TASKS",
                "TODOIST_UPDATE_TASK",
                "TODOIST_CLOSE_TASK",
                "TODOIST_GET_ALL_PROJECTS",
                "TODOIST_CREATE_PROJECT",
                "TODOIST_CREATE_SECTION",
            ],
            memory_prompt=TODOIST_MEMORY_PROMPT,
        ),
        content=TODOIST_CONTENT,
    ),
    OAuthIntegration(
        id="microsoft_teams",
        name="Microsoft Teams",
        category=IntegrationCategory.COMMUNICATION,
        description="Collaborate with teams, send messages, manage channels, and automate team workflows",
        provider="microsoft_teams",
        available=True,
        short_name="teams",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_0kzvAbsi2xu3",
            toolkit="MICROSOFT_TEAMS",
            toolkit_version="20260107_00",
        ),
        destructive_tools=MICROSOFT_TEAMS_DESTRUCTIVE_TOOLS,
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="microsoft_teams_agent",
            tool_space="microsoft_teams",
            domain="team collaboration and communication",
            capabilities="reading chats and channels, sending messages, managing channels, scheduling meetings, managing teams, file sharing, chat operations, call management, and automating team workflows",
            use_cases="team messaging, channel management, meeting coordination, file sharing, or any Microsoft Teams collaboration task",
            system_prompt=MICROSOFT_TEAMS_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "MICROSOFT_TEAMS_CUSTOM_GATHER_CONTEXT",
                "MICROSOFT_TEAMS_TEAMS_POST_CHAT_MESSAGE",
                "MICROSOFT_TEAMS_TEAMS_POST_CHANNEL_MESSAGE",
                "MICROSOFT_TEAMS_CHATS_GET_ALL_CHATS",
                "MICROSOFT_TEAMS_TEAMS_LIST_CHAT_MESSAGES",
                "MICROSOFT_TEAMS_TEAMS_LIST",
                "MICROSOFT_TEAMS_TEAMS_LIST_CHANNELS",
                "MICROSOFT_TEAMS_CREATE_MEETING",
            ],
            memory_prompt=MICROSOFT_TEAMS_MEMORY_PROMPT,
        ),
        content=MICROSOFT_TEAMS_CONTENT,
    ),
    OAuthIntegration(
        id="zoom",
        name="Zoom",
        category=IntegrationCategory.COMMUNICATION,
        description="Create and manage Zoom meetings, webinars, and video conferencing",
        provider="zoom",
        available=True,
        short_name="zoom",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_fABNBG17lf2A",
            toolkit="ZOOM",
            toolkit_version="20260130_00",
        ),
        destructive_tools=ZOOM_DESTRUCTIVE_TOOLS,
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="zoom_agent",
            tool_space="zoom",
            domain="video conferencing and webinar management",
            capabilities="reading meetings, summaries and recordings, creating meetings, scheduling webinars, managing participants, cloud recording, meeting invitations, attendance tracking, and automating video conferencing workflows",
            use_cases="scheduling meetings, managing webinars, recording conferences, tracking attendance, or any Zoom video conferencing task",
            system_prompt=ZOOM_AGENT_SYSTEM_PROMPT,
            memory_prompt=ZOOM_MEMORY_PROMPT,
        ),
        content=ZOOM_CONTENT,
    ),
    OAuthIntegration(
        id="googlemeet",
        name="Google Meet",
        category=IntegrationCategory.COMMUNICATION,
        description="Schedule and manage video meetings with Google Meet",
        provider="googlemeet",
        available=True,
        short_name="meet",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_GsHKAmsiGvz1",
            toolkit="GOOGLEMEET",
            toolkit_version="20260107_00",
        ),
        destructive_tools=GOOGLEMEET_DESTRUCTIVE_TOOLS,
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="google_meet_agent",
            tool_space="googlemeet",
            domain="video conferencing and meeting management",
            capabilities="reading past meetings and transcripts, scheduling meetings, managing video conferences, creating meeting links, and organizing virtual collaboration",
            use_cases="scheduling video meetings, managing Google Meet conferences, or virtual collaboration tasks",
            use_direct_tools=True,
            disable_retrieve_tools=True,
            system_prompt=GOOGLE_MEET_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "GOOGLEMEET_CUSTOM_GATHER_CONTEXT",
            ],
            memory_prompt=GOOGLE_MEET_MEMORY_PROMPT,
        ),
        content=GOOGLEMEET_CONTENT,
    ),
    OAuthIntegration(
        id="google_maps",
        name="Google Maps",
        category=IntegrationCategory.PLACES,
        description="Search locations, get directions, and manage place information",
        provider="google_maps",
        available=True,
        short_name="maps",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_vy6NqsFlzLuO",
            toolkit="GOOGLE_MAPS",
            toolkit_version="20260107_00",
        ),
        destructive_tools=GOOGLE_MAPS_DESTRUCTIVE_TOOLS,
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="google_maps_agent",
            tool_space="google_maps",
            domain="location and navigation services",
            capabilities="searching locations, getting directions, finding places, analyzing geographic data, and managing location information",
            use_cases="location search, getting directions, finding nearby places, or any Google Maps operation",
            system_prompt=GOOGLE_MAPS_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "GOOGLE_MAPS_CUSTOM_GATHER_CONTEXT",
                "GOOGLE_MAPS_NEARBY_SEARCH",
                "GOOGLE_MAPS_TEXT_SEARCH",
                "GOOGLE_MAPS_GET_PLACE_DETAILS",
                "GOOGLE_MAPS_GET_DIRECTION",
                "GOOGLE_MAPS_GET_ROUTE",
                "GOOGLE_MAPS_AUTOCOMPLETE",
                "GOOGLE_MAPS_GEOCODE_ADDRESS",
            ],
            memory_prompt=GOOGLE_MAPS_MEMORY_PROMPT,
        ),
        content=GOOGLE_MAPS_CONTENT,
    ),
    OAuthIntegration(
        id="asana",
        name="Asana",
        category=IntegrationCategory.TASKS,
        description="Manage projects, tasks, and team workflows with comprehensive project management",
        provider="asana",
        available=True,
        short_name="asana",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_gF2RuhulKw3I",
            toolkit="ASANA",
            toolkit_version="20260107_00",
        ),
        destructive_tools=ASANA_DESTRUCTIVE_TOOLS,
        associated_triggers=[
            TriggerConfig(
                slug="ASANA_TASK_CREATED",
                name="Task Trigger",
                description="Triggered when a new task is created in a monitored project.",
                auto_activate=False,
                workflow_trigger_schema=WorkflowTriggerSchema(
                    slug="asana_task_trigger",
                    composio_slug="ASANA_TASK_CREATED",
                    name="Task Trigger",
                    description="Triggered when a new task is created in a monitored project.",
                    config_schema={
                        "project_gid": TriggerConfigFieldSchema(
                            type="string",
                            description="Asana GID of the project to monitor (required).",
                            default="",
                        ),
                    },
                ),
            ),
        ],
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="asana_agent",
            tool_space="asana",
            domain="project and task management",
            capabilities="reading and searching tasks, creating tasks, managing projects, organizing workflows, assigning work, tracking progress, and building team collaboration systems",
            use_cases="project management, task organization, team collaboration, or any Asana workflow operation",
            system_prompt=ASANA_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "ASANA_CUSTOM_GATHER_CONTEXT",
                "ASANA_CREATE_A_TASK",
                "ASANA_SEARCH_TASKS_IN_WORKSPACE",
                "ASANA_UPDATE_A_TASK",
                "ASANA_GET_TASKS_FROM_A_PROJECT",
                "ASANA_CREATE_A_PROJECT",
                "ASANA_GET_WORKSPACE_PROJECTS",
                "ASANA_GET_MULTIPLE_WORKSPACES",
            ],
            memory_prompt=ASANA_MEMORY_PROMPT,
        ),
        content=ASANA_CONTENT,
    ),
    OAuthIntegration(
        id="trello",
        name="Trello",
        category=IntegrationCategory.TASKS,
        description="Organize projects with boards, lists, and cards for visual task management",
        provider="trello",
        available=True,
        short_name="trello",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_nMjBqOcjLTGW",
            toolkit="TRELLO",
            toolkit_version="20260107_00",
        ),
        destructive_tools=TRELLO_DESTRUCTIVE_TOOLS,
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="trello_agent",
            tool_space="trello",
            domain="visual project management",
            capabilities="reading boards and cards, creating boards, managing cards, organizing lists, tracking workflows, assigning tasks, and building visual project systems",
            use_cases="board management, card organization, visual task tracking, or any Trello operation",
            system_prompt=TRELLO_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "TRELLO_CUSTOM_GATHER_CONTEXT",
                "TRELLO_ADD_CARDS",
                "TRELLO_GET_LISTS_CARDS_BY_ID_LIST",
                "TRELLO_UPDATE_CARDS_ID_LIST_BY_ID_CARD",
                "TRELLO_GET_BOARDS_BY_ID_BOARD",
                "TRELLO_ADD_LISTS",
                "TRELLO_UPDATE_CARDS_DUE_BY_ID_CARD",
                "TRELLO_GET_SEARCH",
            ],
            memory_prompt=TRELLO_MEMORY_PROMPT,
        ),
        content=TRELLO_CONTENT,
    ),
    OAuthIntegration(
        id="instagram",
        name="Instagram",
        category=IntegrationCategory.SOCIAL,
        description="Manage your Instagram account, post content, and engage with your audience",
        provider="instagram",
        available=True,
        short_name="instagram",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_JP45uYkUcjVV",
            toolkit="INSTAGRAM",
            toolkit_version="20260107_00",
        ),
        destructive_tools=INSTAGRAM_DESTRUCTIVE_TOOLS,
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="instagram_agent",
            tool_space="instagram",
            domain="social media content and engagement",
            capabilities="reading posts, comments and messages, posting content, managing stories, engaging with followers, analyzing insights, and building social media presence",
            use_cases="posting to Instagram, managing content, engaging with audience, or social media management tasks",
            system_prompt=INSTAGRAM_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "INSTAGRAM_CUSTOM_GATHER_CONTEXT",
                "INSTAGRAM_GET_USER_INFO",
                "INSTAGRAM_CREATE_MEDIA_CONTAINER",
                "INSTAGRAM_POST_IG_USER_MEDIA_PUBLISH",
                "INSTAGRAM_GET_IG_USER_MEDIA",
                "INSTAGRAM_GET_IG_MEDIA",
                "INSTAGRAM_GET_IG_MEDIA_COMMENTS",
                "INSTAGRAM_REPLY_TO_COMMENT",
            ],
            memory_prompt=INSTAGRAM_MEMORY_PROMPT,
        ),
        content=INSTAGRAM_CONTENT,
    ),
    OAuthIntegration(
        id="clickup",
        name="ClickUp",
        category=IntegrationCategory.TASKS,
        description="Manage tasks, projects, and workflows with comprehensive project management",
        provider="clickup",
        available=True,
        short_name="clickup",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_cyT9vqo3pcF3",
            toolkit="CLICKUP",
            toolkit_version="20260107_00",
        ),
        destructive_tools=CLICKUP_DESTRUCTIVE_TOOLS,
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="clickup_agent",
            tool_space="clickup",
            domain="comprehensive project management",
            capabilities="reading and searching tasks, managing tasks, organizing projects, tracking time, building workflows, assigning work, and comprehensive productivity management",
            use_cases="task management, project organization, time tracking, or any ClickUp operation",
            system_prompt=CLICKUP_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "CLICKUP_CUSTOM_GATHER_CONTEXT",
                "CLICKUP_CREATE_TASK",
                "CLICKUP_GET_TASKS",
                "CLICKUP_GET_TASK",
                "CLICKUP_UPDATE_TASK",
                "CLICKUP_GET_SPACES",
                "CLICKUP_GET_LISTS",
                "CLICKUP_GET_FOLDERS",
            ],
            memory_prompt=CLICKUP_MEMORY_PROMPT,
        ),
        content=CLICKUP_CONTENT,
    ),
    OAuthIntegration(
        id="calcom",
        name="Cal.com",
        category=IntegrationCategory.EMAIL_CALENDAR,
        description="Manage bookings, availability, and booking links on Cal.com",
        provider="calcom",
        available=True,
        short_name="calcom",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_XMP6oWtpVJ5v",
            toolkit="CAL",
            toolkit_version="20260721_00",
        ),
        destructive_tools=CALCOM_DESTRUCTIVE_TOOLS,
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="calcom_agent",
            tool_space="calcom",
            domain="booking pages and meeting scheduling",
            capabilities="listing and inspecting bookings, checking available slots, booking meetings on event types, rescheduling, cancelling and declining bookings, and sharing booking links",
            use_cases="checking Cal.com bookings, booking or rescheduling a meeting, sharing a Cal.com link, or any Cal.com scheduling task",
            system_prompt=CALCOM_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "CAL_RETRIEVE_MY_INFORMATION",
                "CAL_FETCH_ALL_BOOKINGS",
                "CAL_RETRIEVE_BOOKING_DETAILS_BY_UID",
                "CAL_LIST_EVENT_TYPES",
                "CAL_GET_AVAILABLE_SLOTS_INFO",
                "CAL_POST_NEW_BOOKING_REQUEST",
                "CAL_RESCHEDULE_BOOKING_BY_UID",
                "CAL_CANCEL_BOOKING_VIA_UID",
            ],
            memory_prompt=CALCOM_MEMORY_PROMPT,
        ),
        content=CALCOM_CONTENT,
    ),
    OAuthIntegration(
        id="calendly",
        name="Calendly",
        category=IntegrationCategory.EMAIL_CALENDAR,
        description="View scheduled meetings, share scheduling links, and manage Calendly events",
        provider="calendly",
        available=True,
        short_name="calendly",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_jrB3rnSaE990",
            toolkit="CALENDLY",
            toolkit_version="20260929_00",
        ),
        destructive_tools=CALENDLY_DESTRUCTIVE_TOOLS,
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="calendly_agent",
            tool_space="calendly",
            domain="appointment scheduling and booking links",
            capabilities="listing scheduled events and invitees, checking event type availability, creating single-use scheduling links, and cancelling scheduled events",
            use_cases="checking Calendly meetings, sharing a Calendly link, seeing who booked, or any Calendly scheduling task",
            system_prompt=CALENDLY_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "CALENDLY_WHO_AM_I",
                "CALENDLY_LIST_EVENT_TYPES",
                "CALENDLY_LIST_SCHEDULED_EVENTS",
                "CALENDLY_GET_EVENT",
                "CALENDLY_LIST_EVENT_INVITEES",
                "CALENDLY_LIST_EVENT_TYPE_AVAILABLE_TIMES",
                "CALENDLY_CREATE_SINGLE_USE_SCHEDULING_LINK",
                "CALENDLY_CANCEL_SCHEDULED_EVENT",
            ],
            # Deprecated upstream; each has a current replacement in the toolkit.
            exclude_tools=[
                "CALENDLY_CREATE_EVENT_INVITEE",
                "CALENDLY_GET_CURRENT_USER",
                "CALENDLY_LIST_EVENTS",
                "CALENDLY_LIST_USER_S_EVENT_TYPES",
            ],
            memory_prompt=CALENDLY_MEMORY_PROMPT,
        ),
        content=CALENDLY_CONTENT,
    ),
    OAuthIntegration(
        id="outlook",
        name="Outlook",
        category=IntegrationCategory.EMAIL_CALENDAR,
        description="Read and draft email, manage your calendar, and schedule meetings in Microsoft Outlook",
        provider="outlook",
        available=True,
        short_name="outlook",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_weUGd8ibo9rW",
            toolkit="OUTLOOK",
            toolkit_version="20261002_00",
        ),
        destructive_tools=OUTLOOK_DESTRUCTIVE_TOOLS,
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="outlook_agent",
            tool_space="outlook",
            domain="Microsoft email and calendar",
            capabilities="reading and searching mail, drafting and sending emails, replying and forwarding, organizing folders, managing calendar events, finding meeting times, and managing contacts",
            use_cases="any Outlook email or calendar task, including reading the inbox, drafting replies, and scheduling meetings",
            system_prompt=OUTLOOK_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "OUTLOOK_LIST_MESSAGES",
                "OUTLOOK_SEARCH_MESSAGES",
                "OUTLOOK_GET_MESSAGE",
                "OUTLOOK_CREATE_DRAFT",
                "OUTLOOK_CREATE_ME_REPLY_DRAFT",
                "OUTLOOK_LIST_EVENTS",
                "OUTLOOK_CALENDAR_CREATE_EVENT",
                "OUTLOOK_FIND_MEETING_TIMES",
            ],
            # Deprecated upstream; each has a current replacement in the toolkit.
            exclude_tools=[
                "OUTLOOK_CREATE_CALENDAR_EVENT",
                "OUTLOOK_CREATE_MASTER_CATEGORY",
                "OUTLOOK_DELETE_EVENT",
                "OUTLOOK_DELETE_ME_MAIL_FOLDERS_MESSAGES_ATTACHMENTS",
                "OUTLOOK_DELETE_MESSAGE_PERMANENTLY_FROM_FOLDER",
                "OUTLOOK_GET_ME_MAIL_FOLDER_MESSAGE_ATTACHMENT",
                "OUTLOOK_LIST_CALENDAR_CALENDAR_VIEW",
                "OUTLOOK_LIST_CONTACTS",
                "OUTLOOK_LIST_ME_EVENT_INSTANCES",
            ],
            memory_prompt=OUTLOOK_MEMORY_PROMPT,
        ),
        content=OUTLOOK_CONTENT,
    ),
    OAuthIntegration(
        id="jira",
        name="Jira",
        category=IntegrationCategory.TASKS,
        description="Track issues, manage sprints, and move work through your Jira workflow",
        provider="jira",
        available=True,
        short_name="jira",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_rY4bylV9zTTN",
            toolkit="JIRA",
            toolkit_version="20261001_00",
        ),
        destructive_tools=JIRA_DESTRUCTIVE_TOOLS,
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="jira_agent",
            tool_space="jira",
            domain="issue tracking and agile project management",
            capabilities="searching issues with JQL, creating and editing issues, transitioning issue status, commenting, assigning, managing sprints, and logging work",
            use_cases="finding or creating Jira issues, moving issues through the workflow, sprint planning, or any Jira task",
            system_prompt=JIRA_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "JIRA_SEARCH_FOR_ISSUES_USING_JQL_POST",
                "JIRA_GET_ISSUE",
                "JIRA_GET_ALL_PROJECTS",
                "JIRA_CREATE_ISSUE",
                "JIRA_EDIT_ISSUE",
                "JIRA_GET_TRANSITIONS",
                "JIRA_TRANSITION_ISSUE",
                "JIRA_ADD_COMMENT",
            ],
            # Deprecated upstream; each has a current replacement in the toolkit.
            exclude_tools=[
                "JIRA_FIND_USERS",
                "JIRA_GET_ISSUE_CREATE_METADATA",
                "JIRA_GET_ISSUE_WORKLOGS",
                "JIRA_LIST_ALL_PROJECTS",
            ],
            memory_prompt=JIRA_MEMORY_PROMPT,
        ),
        content=JIRA_CONTENT,
    ),
    OAuthIntegration(
        id="dropbox",
        name="Dropbox",
        category=IntegrationCategory.FILES_NOTES,
        description="Search, read, organize, and share files in your Dropbox",
        provider="dropbox",
        available=True,
        short_name="dropbox",
        managed_by="composio",
        composio_config=ComposioConfig(
            auth_config_id="ac_Jh5p6r9ee6ns",
            toolkit="DROPBOX",
            toolkit_version="20261001_00",
        ),
        destructive_tools=DROPBOX_DESTRUCTIVE_TOOLS,
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="dropbox_agent",
            tool_space="dropbox",
            domain="cloud file storage and sharing",
            capabilities="searching files and folders, listing folders, reading files, uploading files, creating and moving folders, restoring revisions, and creating share links",
            use_cases="finding a file, reading or summarising a document, organizing folders, sharing a file, or any Dropbox operation",
            system_prompt=DROPBOX_AGENT_SYSTEM_PROMPT,
            auto_bind_tools=[
                "DROPBOX_SEARCH_FILE_OR_FOLDER",
                "DROPBOX_LIST_FILES_IN_FOLDER",
                "DROPBOX_GET_METADATA",
                "DROPBOX_READ_FILE",
                "DROPBOX_UPLOAD_FILE",
                "DROPBOX_CREATE_FOLDER",
                "DROPBOX_MOVE_FILE_OR_FOLDER",
                "DROPBOX_CREATE_SHARED_LINK",
            ],
            # Deprecated upstream; each has a current replacement in the toolkit.
            exclude_tools=[
                "DROPBOX_CREATE_SHARED_LINK_SIMPLE",
                "DROPBOX_DELETE_FILE_OR_FOLDER",
                "DROPBOX_LIST_FOLDERS",
            ],
            memory_prompt=DROPBOX_MEMORY_PROMPT,
        ),
        content=DROPBOX_CONTENT,
    ),
    # MCP Integrations (no authentication required)
    OAuthIntegration(
        id="deepwiki",
        name="DeepWiki",
        category=IntegrationCategory.DEVELOPER,
        description="AI-powered documentation for any GitHub repository. Ask questions and explore codebases.",
        provider="deepwiki",
        available=True,
        short_name="deepwiki",
        managed_by="mcp",
        mcp_config=MCPConfig(
            server_url="https://mcp.deepwiki.com/mcp",
        ),
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="deepwiki_agent",
            tool_space="deepwiki",
            domain="GitHub repository documentation and code understanding",
            capabilities="reading wiki structure, viewing documentation contents, asking questions about any GitHub repository",
            use_cases="exploring codebases, understanding repositories, asking questions about GitHub projects",
            system_prompt=DEEPWIKI_AGENT_SYSTEM_PROMPT,
            use_direct_tools=True,
            disable_retrieve_tools=True,
            memory_prompt=DEEPWIKI_MEMORY_PROMPT,
        ),
        content=DEEPWIKI_CONTENT,
    ),
    # HackerNews MCP (unauthenticated, Composio hosted)
    OAuthIntegration(
        id="hackernews",
        name="Hacker News",
        category=IntegrationCategory.NEWS,
        description="Browse and search Hacker News stories, comments, and discussions.",
        provider="hackernews",
        available=True,
        short_name="hn",
        managed_by="mcp",
        mcp_config=composio_mcp_config("hackernews"),
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="hackernews_agent",
            tool_space="hackernews",
            domain="tech news and discussions",
            capabilities="browsing Hacker News, searching stories, reading comments and discussions",
            use_cases="checking top stories, searching for tech news, reading discussions",
            system_prompt=HACKERNEWS_AGENT_SYSTEM_PROMPT,
            use_direct_tools=True,
            disable_retrieve_tools=True,
            memory_prompt=HACKERNEWS_MEMORY_PROMPT,
        ),
        content=HACKERNEWS_CONTENT,
    ),
    # Yelp MCP (unauthenticated, Composio hosted)
    OAuthIntegration(
        id="yelp",
        name="Yelp",
        category=IntegrationCategory.PLACES,
        description="Search for local businesses, restaurants, and read reviews.",
        provider="yelp",
        available=True,
        short_name="yelp",
        managed_by="mcp",
        mcp_config=composio_mcp_config("yelp"),
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="yelp_agent",
            tool_space="yelp",
            domain="local business search and reviews",
            capabilities="searching local businesses, finding restaurants, reading reviews, getting business information",
            use_cases="finding restaurants, searching local services, reading reviews",
            system_prompt=YELP_AGENT_SYSTEM_PROMPT,
            use_direct_tools=True,
            disable_retrieve_tools=True,
            memory_prompt=YELP_MEMORY_PROMPT,
        ),
        content=YELP_CONTENT,
    ),
    # Context7 MCP (Smithery-hosted, OAuth via MCP spec discovery)
    OAuthIntegration(
        id="context7",
        name="Context7",
        category=IntegrationCategory.DEVELOPER,
        description="Fetch up-to-date, version-specific documentation and code examples for any library or framework.",
        provider="context7",
        available=True,
        is_featured=False,
        short_name="context7",
        managed_by="mcp",
        mcp_config=MCPConfig(
            server_url="https://server.smithery.ai/@upstash/context7-mcp",
            requires_auth=True,
        ),
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="context7_agent",
            tool_space="context7",
            domain="library documentation and code examples",
            capabilities="resolving library identifiers, fetching up-to-date documentation, providing version-specific code examples, eliminating hallucinated APIs",
            use_cases="getting accurate documentation, finding code examples, checking API references, learning about libraries",
            system_prompt=CONTEXT7_AGENT_SYSTEM_PROMPT,
            memory_prompt=CONTEXT7_MEMORY_PROMPT,
        ),
        content=CONTEXT7_CONTENT,
    ),
    # Perplexity MCP (Smithery-hosted, OAuth via MCP spec discovery)
    OAuthIntegration(
        id="perplexity",
        name="Perplexity",
        category=IntegrationCategory.AI_ML,
        description="AI-powered web search with detailed, contextually relevant results and citations.",
        provider="perplexity",
        available=True,
        is_featured=True,
        short_name="perplexity",
        managed_by="mcp",
        mcp_config=MCPConfig(
            server_url="https://server.smithery.ai/@arjunkmrm/perplexity-search",
            requires_auth=True,
        ),
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="perplexity_agent",
            tool_space="perplexity",
            domain="AI-powered web search",
            capabilities="performing comprehensive web searches, providing contextually relevant results with citations, filtering by recency",
            use_cases="web searches, research, finding current information, fact-checking, getting cited answers",
            system_prompt=PERPLEXITY_AGENT_SYSTEM_PROMPT,
            memory_prompt=PERPLEXITY_MEMORY_PROMPT,
        ),
        content=PERPLEXITY_CONTENT,
    ),
    # AgentMail MCP (OAuth via MCP spec discovery)
    OAuthIntegration(
        id="agentmail",
        name="AgentMail",
        category=IntegrationCategory.EMAIL_CALENDAR,
        description="AgentMail is the email inbox API for AI agents. It gives agents their own email inboxes, like Gmail does for humans.",
        provider="agentmail",
        available=True,
        is_featured=True,
        short_name="agentmail",
        managed_by="mcp",
        mcp_config=MCPConfig(
            server_url="https://mcp.agentmail.to",
            requires_auth=True,
        ),
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="agentmail_agent",
            tool_space="agentmail",
            domain="email management and automation",
            capabilities="sending emails, receiving emails, managing inboxes, email automation, programmatic email handling",
            use_cases="sending automated emails, managing email workflows, email integration, inbox management",
            system_prompt=AGENTMAIL_AGENT_SYSTEM_PROMPT,
            memory_prompt=AGENTMAIL_MEMORY_PROMPT,
        ),
        content=AGENTMAIL_CONTENT,
    ),
    # PostHog MCP (OAuth via MCP spec discovery)
    OAuthIntegration(
        id="posthog",
        name="PostHog",
        category=IntegrationCategory.ANALYTICS,
        description="Product analytics and experimentation platform - track events, analyze user funnels, run A/B tests, manage feature flags, and query session recordings.",
        provider="posthog",
        available=True,
        is_featured=True,
        short_name="posthog",
        managed_by="mcp",
        mcp_config=MCPConfig(
            # split_writes: PostHog's default mode lists one exec tool its server declares
            # not read-only, so nothing reads it; split, exec-read is declared read-only.
            server_url="https://mcp.posthog.com/mcp?split_writes=true",
            requires_auth=True,
        ),
        result_auth_error_codes=("INVALID_API_KEY",),
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="posthog_agent",
            tool_space="posthog",
            domain="product analytics and experimentation",
            capabilities="tracking events, analyzing funnels, running A/B tests, managing feature flags, querying session recordings, creating dashboards",
            use_cases="product analytics, user behavior analysis, A/B testing, feature flag management, session replay analysis",
            system_prompt=POSTHOG_AGENT_SYSTEM_PROMPT,
            # PostHog's MCP runs in CLI mode, split: exec-read and exec-write wrap every
            # PostHog tool, reached via search/info/schema/call subcommands.
            auto_bind_tools=["exec-read", "exec-write"],
            memory_prompt=POSTHOG_MEMORY_PROMPT,
        ),
        content=POSTHOG_CONTENT,
    ),
    *CONNECTOR_CATALOG,
    *(
        _mcp_server_integration(server, category)
        for category, servers in MCP_SERVERS.items()
        for server in servers
    ),
]

check_auth_config_ids(
    OAUTH_INTEGRATIONS,
    settings.COMPOSIO_AUTH_CONFIG_OVERRIDES,
    origin="COMPOSIO_AUTH_CONFIG_OVERRIDES",
)
check_mcp_server_ids(settings.COMPOSIO_MCP_SERVER_OVERRIDES, origin="COMPOSIO_MCP_SERVER_OVERRIDES")


# Resolved by id like the catalog, but in no list of it: see app/config/mcp_directory.py.
MCP_DIRECTORY: tuple[OAuthIntegration, ...] = tuple(
    _mcp_server_integration(
        entry.server, entry.category, requires_auth=entry.requires_auth, origin="directory"
    )
    for entry in MCP_DIRECTORY_SERVERS
)

_instance_integrations: tuple[OAuthIntegration, ...] = ()
_user_toolkit_integrations: tuple[OAuthIntegration, ...] = ()
_instance_catalog_version = 0


def all_integrations() -> tuple[OAuthIntegration, ...]:
    """Return the code catalog followed by the toolkits this instance's admin enabled."""
    return (*OAUTH_INTEGRATIONS, *_instance_integrations)


def known_integrations() -> tuple[OAuthIntegration, ...]:
    """Return the catalog, every toolkit any user added and the MCP directory; for resolving, never for listing."""
    return (*all_integrations(), *_user_toolkit_integrations, *MCP_DIRECTORY)


def instance_catalog_version() -> int:
    """Return a counter bumped on every change to the instance or user toolkit layers, for keying caches."""
    return _instance_catalog_version


_T = TypeVar("_T")


class CatalogCached(Generic[_T]):
    """A zero-argument builder over the integration catalog, rebuilt when a toolkit layer changes."""

    # Set by update_wrapper, so the cached builder keeps its builder's name and doc.
    __name__: str
    __wrapped__: Callable[[], _T]

    def __init__(self, build: Callable[[], _T]) -> None:
        self._build = build
        self._entry: tuple[int, _T] | None = None
        update_wrapper(self, build)

    def __call__(self) -> _T:
        version = instance_catalog_version()
        if self._entry is None or self._entry[0] != version:
            self._entry = (version, self._build())
        return self._entry[1]

    def cache_clear(self) -> None:
        self._entry = None


def shadowing_ids(
    candidates: Sequence[OAuthIntegration], existing: Sequence[OAuthIntegration]
) -> list[str]:
    """Return the ids of candidates sharing an id or Composio toolkit with an existing integration."""
    existing_ids = {i.id for i in existing}
    existing_toolkits = {i.composio_config.toolkit.upper() for i in existing if i.composio_config}
    return sorted(
        i.id
        for i in candidates
        if i.id in existing_ids
        or (i.composio_config and i.composio_config.toolkit.upper() in existing_toolkits)
    )


def set_instance_integrations(integrations: Sequence[OAuthIntegration]) -> None:
    """Replace this pod's instance-enabled integrations; refuse any that shadow a code one.

    A user-added toolkit the admin now enables is dropped from the user layer: the instance wins.
    """
    shadowing = shadowing_ids(integrations, OAUTH_INTEGRATIONS)
    if shadowing:
        raise ValueError(f"Instance integrations shadow code integrations: {shadowing}")
    global _instance_integrations, _user_toolkit_integrations, _instance_catalog_version
    _instance_integrations = tuple(integrations)
    superseded = set(shadowing_ids(_user_toolkit_integrations, _instance_integrations))
    _user_toolkit_integrations = tuple(
        i for i in _user_toolkit_integrations if i.id not in superseded
    )
    _instance_catalog_version += 1


def set_user_toolkit_integrations(integrations: Sequence[OAuthIntegration]) -> None:
    """Replace this pod's user-added toolkits; refuse any that shadow a code or instance one."""
    shadowing = shadowing_ids(integrations, all_integrations())
    if shadowing:
        raise ValueError(f"User toolkits shadow catalog integrations: {shadowing}")
    global _user_toolkit_integrations, _instance_catalog_version
    _user_toolkit_integrations = tuple(integrations)
    _instance_catalog_version += 1


def get_integration_by_id(integration_id: str) -> OAuthIntegration | None:
    """Return the matching integration, or None if no integration has this id."""
    return next((i for i in known_integrations() if i.id == integration_id), None)


#: Other URLs users paste for a built-in server; each resolves to that integration.
SERVER_URL_ALIASES: dict[str, tuple[str, ...]] = {"posthog": ("https://mcp.posthog.com/mcp",)}


def get_integration_by_server_url(server_url: str) -> OAuthIntegration | None:
    """Return the MCP integration served at the given server URL (normalized match), or None."""
    normalized = normalize_server_url(server_url)
    return next(
        (
            i
            for i in known_integrations()
            if i.mcp_config
            and normalized
            in {
                normalize_server_url(url)
                for url in (i.mcp_config.server_url, *SERVER_URL_ALIASES.get(i.id, ()))
            }
        ),
        None,
    )


def find_integration_by_name(name: str) -> OAuthIntegration | None:
    """Return the integration whose id, name or short name equals the given name (case-insensitive)."""
    search_name = name.lower().strip()
    return next(
        (
            i
            for i in known_integrations()
            if search_name in {n.lower() for n in (i.id, i.name, i.short_name) if n}
        ),
        None,
    )


def integrations_for_provider(provider_key: str) -> list[OAuthIntegration]:
    """Return every integration that reaches one provider, by OAuthIntegration.provider_key."""
    return [i for i in all_integrations() if i.provider_key == provider_key]


def canonical_integration_id(integration_id: str) -> str:
    """Return the id a retired spelling was renamed to; any other id as it is."""
    return next(
        (i.id for i in all_integrations() if integration_id in i.legacy_ids), integration_id
    )


def get_short_name_mapping() -> dict[str, str]:
    """Get mapping of short names to integration IDs."""
    return {i.short_name: i.id for i in all_integrations() if i.short_name}


def get_composio_integrations_by_provider() -> dict[str, OAuthIntegration]:
    """Map each Composio-managed integration's provider to the integration."""
    return {
        integration.provider: integration
        for integration in known_integrations()
        if integration.managed_by == "composio"
    }


def get_integration_by_toolkit(toolkit: str) -> OAuthIntegration | None:
    """Get an integration by its Composio toolkit slug (case-insensitive)."""
    normalized = toolkit.upper()
    return next(
        (
            i
            for i in known_integrations()
            if i.composio_config and i.composio_config.toolkit.upper() == normalized
        ),
        None,
    )


def get_integration_by_tool_slug(tool_name: str) -> OAuthIntegration | None:
    """Get the Composio integration a tool slug belongs to ("GMAIL_SEND_EMAIL" -> gmail).

    Composio slugs are TOOLKIT_ACTION; the longest matching toolkit wins so a
    toolkit that prefixes another's name cannot claim its tools.
    """
    matches = [
        (i.composio_config.toolkit, i)
        for i in known_integrations()
        if i.composio_config and tool_name.startswith(f"{i.composio_config.toolkit.upper()}_")
    ]
    if not matches:
        return None
    return max(matches, key=lambda match: len(match[0]))[1]


def get_memory_extraction_prompt(integration_id: str) -> str | None:
    """Get the memory extraction prompt for an integration, or None. Single source of truth."""
    integration = get_integration_by_id(integration_id)
    if not integration or not integration.subagent_config:
        return None
    return integration.subagent_config.memory_prompt
