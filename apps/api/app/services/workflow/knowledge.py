"""Compact ground-truth hint for the workflow assistant.

The workflow assistant authors prompts that name integrations and trigger slugs.
To stay anchored to what the user actually has, it gets ONE compact line of their
connected integrations up front, then calls the discovery tools
(find_integrations, search_integration_tools, search_triggers) for exact ids,
capabilities, and trigger config on demand. This keeps the per-run context small
and the names accurate, instead of injecting the whole catalog every run.
"""

from app.constants.chat import ConversationSource
from app.constants.integrations import IntegrationStatus
from app.services.integrations.my_integrations import get_my_integrations
from app.services.platform_link_service import PlatformLinkService


async def build_connected_integrations_hint(user_id: str) -> str:
    """Return a compact block naming THIS user's connected integrations and the chat apps they talk to GAIA on."""
    mine = (await get_my_integrations(user_id)).integrations
    connected = [i for i in mine if i.status == IntegrationStatus.CONNECTED]
    chats = [
        ConversationSource(platform).display_name
        for platform in await PlatformLinkService.get_linked_platforms(user_id)
    ]

    names = ", ".join(f"{i.name} (`{i.id}`)" for i in connected) if connected else "(none yet)"

    return (
        "# Connected integrations (ground truth for THIS user)\n"
        f"{names}\n\n"
        "# Built-in tools (always available, no connection needed)\n"
        "Weather forecasts (`get_weather`), web search & reading (`web_search_tool`, "
        "`fetch_webpages`), GAIA Todos & Projects (`todos`), Reminders (`reminders`), "
        "Journal (`get_journal`, `search_journal`), Memory, In-app/channel Notifications, "
        "and Sandbox Files. Never ask the user to connect an external weather, search, "
        "todo, reminder, journal, or notification integration — these built-in tools are "
        "always available for every user (leave `integration_ids: []` for them).\n\n"
        "Build the workflow around what is connected plus built-in tools. For exact "
        "integration ids, tool capabilities, or triggers, call find_integrations, "
        "search_integration_tools, and search_triggers; never guess them. Suggest "
        "connecting a not-connected integration only when the user named an external "
        "service that is not built-in and the workflow cannot run without it.\n\n"
        "# Chat apps the user talks to GAIA on\n"
        f"{', '.join(chats) if chats else '(none: the GAIA app only)'}\n\n"
        "Sending the result to the user, in a chat app or the GAIA app, is the workflow's "
        "delivery and needs no integration: GAIA sends every run's result to where the user is "
        'reached. So "remind me", "send it to me" or "in this Telegram chat" never '
        "puts that chat app in integration_ids, and never asks the user to connect it."
    )
