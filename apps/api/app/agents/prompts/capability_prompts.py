"""What GAIA can do, written from the code that does it.

This block is generated from the trigger kinds, the integration catalog and the
built-in tasks, so a new one shows up here without anyone editing prose, and
nothing here can drift from what the product ships.

Prompt prose rules apply (no dashes, human voice); the hygiene tests scan the
rendered prompt.
"""

from collections import Counter

from app.config.oauth_config import all_integrations, get_integration_by_id
from app.constants.task_work import INBOX_DESK_LEAD_HOURS, INBOX_DESK_TITLE
from app.constants.tasks import TriggerKind
from app.models.chat_models import BOT_CONVERSATION_SOURCES, ConversationSource
from app.services.system_workflows.behaviour import SystemTask
from app.services.system_workflows.definitions import SYSTEM_TASKS_BY_INTEGRATION

CAPABILITY_SECTION_HEADER = "## What GAIA can do (written from the code, so it is ground truth)"

_TASKS = (
    "TASKS: everything to do or be reminded of is a task, and each one is done by the user or by "
    "GAIA. A task carries a title, details, up to ten labels, a priority (high, medium, low or "
    "none), a due date in the user's timezone and subtasks. One the user does can have a bell: a "
    "message at a time, once or repeating. One GAIA does is worked with the user's connected tools "
    "(read mail, draft replies, search the web, message the user) and keeps notes on what it "
    "found, its files and every past run. The user can edit, pause, run now or delete any task, "
    "and says in plain words what they want and when. A result reaches them where they are, or "
    "stays silent when they asked for that."
)

_MEMORY = (
    "MEMORY: GAIA remembers what the user tells it (people, preferences, context, how they "
    "like things written) without being asked, keeps living notes about the user, the people "
    "around them and their running agenda, and forgets anything the moment they ask."
)

_RESEARCH = (
    "RESEARCH, WRITING, FILES: GAIA searches the web, reads pages and runs a deep research "
    "pass that reports back; drafts mail, documents and posts in the user's voice; generates "
    "images; and works on files in a sandbox the user can download from."
)

#: Display names for the bot platforms; the enum values are lowercase slugs.
_CHANNEL_NAMES: dict[ConversationSource, str] = {
    ConversationSource.WHATSAPP: "WhatsApp",
    ConversationSource.TELEGRAM: "Telegram",
    ConversationSource.DISCORD: "Discord",
    ConversationSource.SLACK: "Slack",
    ConversationSource.IMESSAGE: "iMessage",
}

_TRIGGER_TEXT: dict[TriggerKind, str] = {
    TriggerKind.AT: "once at a time (at 3pm, in two hours, tomorrow at 9)",
    TriggerKind.SCHEDULE: "on a repeat in the user's timezone (daily at 8am, weekdays at 9, every "
    "Monday), optionally ending on a day or after a number of times",
    TriggerKind.EVENT: "an event in a connected app (a calendar event starting soon, new mail, a "
    "repo event)",
    TriggerKind.WEBHOOK: "a request to the task's own URL, from any service that can send one",
    TriggerKind.WATCH: "something GAIA keeps checking (a price passing a limit, a status changing, "
    "a new item in a list, nobody replying by a day, a site going down)",
    TriggerKind.TASK: "another task finishing",
}


def _describe_task(integration_name: str, made: SystemTask) -> str:
    """Say what a built-in task does; its description already says when it runs."""
    return f"- {integration_name}: {made.request.title}. {made.description}"


def _integration_name(integration_id: str) -> str:
    integration = get_integration_by_id(integration_id)
    return integration.name if integration else integration_id


def _integrations_line() -> str:
    by_category = Counter(integration.category for integration in all_integrations())
    categories = ", ".join(
        f"{count} {category.replace('_', ' ')}" for category, count in by_category.most_common()
    )
    return (
        f"INTEGRATIONS: {len(all_integrations())} services the user can connect ({categories}). "
        "GAIA can search them for what the user needs and show a connect card in chat. Nothing "
        "runs on a service before it is connected; once it is, GAIA gets that service's tools, "
        "and the built-in tasks below switch on by themselves. Beyond the catalog, GAIA can "
        "add any remote MCP server by its URL (a vendor's official server or the user's own; "
        "no auth, OAuth, or a token entered in a secure form, never in chat) and use its tools "
        "the same way, and custom servers can be published to a community marketplace that "
        "integration search also covers."
    )


def _channels_line() -> str:
    names = ", ".join(
        _CHANNEL_NAMES[source]
        for source in sorted(BOT_CONVERSATION_SOURCES, key=lambda s: _CHANNEL_NAMES[s])
    )
    return (
        f"CHANNELS: the user can text GAIA on {names} as well as the web app. Task results, "
        "reminders and briefs go to the one place the user is active (a linked chat app or the "
        "GAIA app). With no chat app to reach, they wait in the GAIA app until it is opened."
    )


def _inbox_desk_line() -> str:
    return (
        f"INBOX DESK: once Gmail is connected, GAIA keeps one task of its own, the {INBOX_DESK_TITLE}, "
        f"that runs every day {INBOX_DESK_LEAD_HOURS}h before the daily brief. It goes through "
        "every connected inbox, opens a task for every thread where the user owes a "
        "reply or is waiting on one, saves reply drafts without sending them, puts personal events from mail on the "
        "calendar, and what it finds goes into the daily brief. It organizes their Gmail or adds "
        "what mail asks of them to their tasks only after they say yes. The user changes when it runs or "
        "what it does by telling GAIA, like any task."
    )


def build_capability_block() -> str:
    """Return the prompt section describing what GAIA can do, ending with the built-in tasks."""
    trigger_kinds = "; ".join(_TRIGGER_TEXT[kind] for kind in TriggerKind)
    triggers = (
        f"WHEN GAIA STARTS A TASK: when the user presses run, or by any of these: {trigger_kinds}."
    )
    tasks_made = "\n".join(
        _describe_task(_integration_name(integration_id), made)
        for integration_id, tasks in SYSTEM_TASKS_BY_INTEGRATION.items()
        for made in tasks
    )
    built_in = (
        "BUILT-IN TASKS: the moment an integration is connected, GAIA sets these up for "
        f"the user automatically (each can be paused, edited or reset to default):\n{tasks_made}"
    )
    # The built-in list stays last: its header is followed by one task per
    # line and nothing else, which is what the model (and a test) reads.
    sections = (
        _TASKS,
        triggers,
        _integrations_line(),
        _channels_line(),
        _MEMORY,
        _RESEARCH,
        _inbox_desk_line(),
        built_in,
    )
    return f"{CAPABILITY_SECTION_HEADER}\n\n" + "\n\n".join(sections)


CAPABILITY_BLOCK = build_capability_block()
