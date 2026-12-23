"""Push Notification Constants."""

from datetime import timedelta
from enum import StrEnum
import re
from typing import Final, Literal

# Maximum devices a user can register for push notifications
MAX_DEVICES_PER_USER = 10

#: How long a notification is kept; the retention purge deletes it after that.
NOTIFICATION_RETENTION: Final = timedelta(days=90)

# Expo push token format: ExponentPushToken[xxx] or ExpoPushToken[xxx]
EXPO_TOKEN_PATTERN = re.compile(r"^Expo(nent)?PushToken\[[a-zA-Z0-9_-]+\]$")


class NotificationChannel(StrEnum):
    """Every surface a notification can be delivered on.

    Single source of truth: the preference model, the endpoint, the repository
    writes and the delivery-time preference lookup all derive from these members,
    so a channel cannot be honoured by delivery while staying invisible in the API.
    """

    INAPP = "inapp"
    TELEGRAM = "telegram"
    DISCORD = "discord"
    WHATSAPP = "whatsapp"
    SLACK = "slack"
    IMESSAGE = "imessage"
    EMAIL = "email"
    #: The GAIA app on the user's phones, by push.
    MOBILE = "mobile"


# Stored on old deliveries only: nothing sends on these now.
#: A push recorded before the phone became a channel of its own.
CHANNEL_TYPE_PUSH: Final = "push"
#: A delivery into the conversation the news came from.
CHANNEL_TYPE_CONVERSATION: Final = "conversation"
#: A channel a notification's delivery is recorded under: a channel, or one since retired.
DeliveryChannelType = NotificationChannel | Literal["push", "conversation"]
#: Every DeliveryChannelType value, for the column CHECK.
DELIVERY_CHANNEL_TYPES: Final = (*NotificationChannel, CHANNEL_TYPE_PUSH, CHANNEL_TYPE_CONVERSATION)
#: The push category the mobile app answers with approve/deny buttons.
APPROVAL_PUSH_CATEGORY: Final = "hil_approval"

EXPO_PUSH_SEND_URL: Final = "https://exp.host/--/api/v2/push/send"
EXPO_PUSH_RECEIPTS_URL: Final = "https://exp.host/--/api/v2/push/getReceipts"
EXPO_PUSH_TIMEOUT_SECONDS: Final = 10.0
#: A phone that has not opened the app for this long no longer counts as reachable: iOS never says that
#: its notifications were switched off, and the app renews its registration each time it opens.
PHONE_REACHABLE_FOR: Final = timedelta(days=30)
#: The standing chat that keeps what GAIA told the phone when no listed chat already holds it.
FROM_GAIA_CONVERSATION_TITLE: Final = "From GAIA"
#: The lock its first message is logged under, and that lock's timing in seconds.
FROM_GAIA_LOCK_PREFIX: Final = "from_gaia_chat:"
FROM_GAIA_LOCK_TIMING: Final[dict[str, float]] = {
    "lease_seconds": 10,
    "acquire_timeout_seconds": 10,
    "renew_seconds": 3,
    "max_hold_seconds": 30,
}
#: How much of a message a push carries; the chat it opens has the rest.
PUSH_BODY_MAX_CHARS: Final = 240
#: One sound a minute: what arrives within it is shown without one, unless it must interrupt.
PUSH_SOUND_KEY: Final = "push_sound:{user_id}"
PUSH_SOUND_GAP_SECONDS: Final = 60
#: How long a push that was not delivered yet is still worth delivering.
PUSH_TTL: Final = timedelta(hours=24)
PUSH_TTL_EXPIRING: Final = timedelta(minutes=10)
PUSH_TTL_USER_TIMED: Final = timedelta(hours=12)
#: Expo's code for a phone that uninstalled the app or turned its token over.
EXPO_DEVICE_GONE_ERROR: Final = "DeviceNotRegistered"
#: The job that sends a push, the prefix of its per-notification id, and its retries: 15 s doubling over 5 tries.
PUSH_SEND_TASK: Final = "send_push"
PUSH_SEND_JOB_PREFIX: Final = "push:"
PUSH_SEND_MAX_TRIES: Final = 5
PUSH_SEND_RETRY_DELAY: Final = timedelta(seconds=15)
#: The job that reads a push's receipts: Expo says to look after 15 minutes, and keeps them for 24 hours.
PUSH_RECEIPTS_TASK: Final = "check_push_receipts"
PUSH_RECEIPTS_DELAY: Final = timedelta(minutes=15)
PUSH_RECEIPTS_MAX_TRIES: Final = 4
#: How long the user has to read news in a chat of GAIA's own apps before their phone rings for it.
PHONE_RING_DELAY: Final = timedelta(seconds=5)
#: The jobs that ring for a reply, and for an approval, still unread by then.
RING_FOR_REPLY_TASK: Final = "ring_for_reply"
RING_FOR_APPROVAL_TASK: Final = "ring_for_approval"
#: The job that sets the app icon's count after a chat was read on another device.
PUSH_BADGE_TASK: Final = "send_badge"
#: The wide event's reason when Expo stayed away through every try.
PUSH_FAILED_REASON: Final = "expo_unavailable"

# External channel types a notification can be delivered on
EXTERNAL_NOTIFICATION_CHANNELS = (
    NotificationChannel.TELEGRAM,
    NotificationChannel.DISCORD,
    NotificationChannel.WHATSAPP,
    NotificationChannel.SLACK,
    NotificationChannel.IMESSAGE,
)

# Every channel type a notification may name explicitly (the tool validates
# against this). One naming none is routed by ``NotificationOrchestrator._route``.
NOTIFICATION_CHANNEL_TYPES = (
    NotificationChannel.INAPP,
    NotificationChannel.MOBILE,
    *EXTERNAL_NOTIFICATION_CHANNELS,
)

# Channels the user can switch on and off. inapp is excluded: it is always
# delivered, so it has no preference to store. The phone's switch is its own
# push registration, so turning it off on one phone leaves the others on.
USER_CONFIGURABLE_CHANNELS = (*EXTERNAL_NOTIFICATION_CHANNELS, NotificationChannel.EMAIL)

# Default enabled state for every user-configurable channel
DEFAULT_CHANNEL_PREFERENCES: dict[str, bool] = {
    channel.value: True for channel in USER_CONFIGURABLE_CHANNELS
}

# Default order in which a proactive message picks its ONE place, the first that reaches
# the user (``users.chat_channel_priority`` overrides it). The phone leads: it only does
# once its notifications are on.
DEFAULT_CHAT_CHANNEL_PRIORITY: tuple[str, ...] = (
    NotificationChannel.MOBILE,
    NotificationChannel.TELEGRAM,
    NotificationChannel.WHATSAPP,
    NotificationChannel.IMESSAGE,
    NotificationChannel.SLACK,
    NotificationChannel.DISCORD,
)

# How long the per-surface "last wrote here" stamps are kept, so the agent can
# still say "last seen on WhatsApp 6 days ago". The window above decides delivery.
PRESENCE_RETENTION_SECONDS = 30 * 24 * 60 * 60


class ProactiveMessageClass(StrEnum):
    """What a message GAIA sends on its own initiative is, which decides if quiet hours hold it."""

    #: GAIA's own news (a workflow result, a todo run's report, a nudge, a
    #: notification): held until the user's quiet hours end.
    ROUTINE = "routine"
    #: A reminder the user set for this time: it arrives when they asked, quiet hours or not.
    USER_TIMED = "user_timed"
    #: A reply to something the user just did (the hello after linking a chat app): expected now.
    USER_TRIGGERED = "user_triggered"
    #: The result of a run the trigger gate let through quiet hours as urgent.
    URGENT = "urgent"
    #: An ask that lapses within minutes (a browser step waiting on the user): held, it expires unanswered.
    EXPIRING = "expiring"


#: Classes delivered even inside the user's quiet hours.
QUIET_HOURS_EXEMPT: frozenset[ProactiveMessageClass] = frozenset(
    {
        ProactiveMessageClass.USER_TIMED,
        ProactiveMessageClass.USER_TRIGGERED,
        ProactiveMessageClass.URGENT,
        ProactiveMessageClass.EXPIRING,
    }
)


# ARQ task that delivers a proactive chat message held for quiet hours, and the
# prefix of its per-message job id.
DEFERRED_CHAT_MESSAGE_TASK = "deliver_deferred_chat_message"
DEFERRED_CHAT_MESSAGE_JOB_PREFIX = "deferred-chat-message:"

# ARQ task that writes a message from facts and sends it (services/conversation/tell.py), the
# prefix of its per-tell job id, and its retry budget: 15 s doubling over 5 tries, ~4 minutes.
TELL_TASK = "tell_user"


class LinkPurpose(StrEnum):
    """What a link under a message GAIA writes opens; the delivery layer attaches it as a button."""

    #: The chat in GAIA a run's results are in.
    OPEN_CHAT = "open_chat"
    #: The live browser the user takes a step in.
    LIVE_BROWSER = "live_browser"
    #: One todo's page, or the todo list.
    OPEN_TODO = "open_todo"
    OPEN_TODOS = "open_todos"
    #: The memories GAIA keeps.
    OPEN_MEMORIES = "open_memories"
    #: The user's public holo card.
    OPEN_HOLO_CARD = "open_holo_card"
    #: The user's workflows, or one workflow run.
    OPEN_WORKFLOWS = "open_workflows"
    OPEN_RUN = "open_run"
    #: Sign back in to, or connect, one integration; its label names the integration.
    RECONNECT = "reconnect"
    #: The plans page, to move to Pro.
    UPGRADE = "upgrade"


#: The label of each link's button: a control's name, never part of the message.
LINK_BUTTON_LABELS: Final[dict[LinkPurpose, str]] = {
    LinkPurpose.OPEN_CHAT: "Open in GAIA",
    LinkPurpose.LIVE_BROWSER: "Open the browser",
    LinkPurpose.OPEN_TODO: "View todo",
    LinkPurpose.OPEN_TODOS: "Review todos",
    LinkPurpose.OPEN_MEMORIES: "View memories",
    LinkPurpose.OPEN_HOLO_CARD: "See your holo card",
    LinkPurpose.OPEN_WORKFLOWS: "View workflows",
    LinkPurpose.OPEN_RUN: "Open this run",
    LinkPurpose.RECONNECT: "Reconnect {name}",
    LinkPurpose.UPGRADE: "Upgrade to Pro",
}

#: The worker job that tells a user's gathered asks, and the prefix of the key marking one waiting.
ASK_BATCH_TASK: Final = "deliver_ask_batch"
ASK_BATCH_SCHEDULED_KEY_PREFIX: Final = "ask-batch-scheduled:"
#: How long a scheduled mark outlives its job's queueing, so a lost job cannot silence the user's asks for good.
ASK_BATCH_SCHEDULED_MARGIN: Final = timedelta(minutes=5)
#: Tries of an ask batch that failed before it handed the message over, and the first wait between them (it doubles).
ASK_BATCH_MAX_TRIES: Final = 4
ASK_BATCH_RETRY_DELAY: Final = timedelta(minutes=2)
#: Where a user's queued browser asks wait for the batch, and how long one waits before it lapses.
ASK_HANDOFFS_KEY_PREFIX: Final = "ask_handoffs:"
ASK_HANDOFFS_TTL_SECONDS: Final = 24 * 60 * 60

TELL_JOB_PREFIX = "tell:"
TELL_MAX_TRIES = 5
# One more pickup than the job retries: a shutdown that cancels the last write must still reach the alert.
TELL_WORKER_MAX_TRIES = TELL_MAX_TRIES + 1
TELL_RETRY_DELAY = timedelta(seconds=15)

# In-app route a notification action redirects to. Shared so the memory-backfill
# and Gmail-personalization notifications can't drift onto different pages.
MEMORY_SETTINGS_URL = "/settings/memory"
#: The user's workflows page.
WORKFLOWS_PATH = "/workflows"
#: The subscription section of settings, where a free user upgrades.
SUBSCRIPTION_SETTINGS_PATH = "/settings?section=subscription"

# A photo caption's limit on Telegram and WhatsApp; post_to_platform_chat carries
# the rest of a longer caption as follow-up text.
CHAT_CAPTION_MAX_CHARS = 1024


class NotificationKind(StrEnum):
    """What a notification is about, stored as its details' kind; a channel may render each its own way."""

    #: The daily brief: its email is the edition.
    BRIEFING_DAILY = "briefing_daily"
    #: The weekly recap: its email is the edition.
    BRIEFING_WEEKLY = "briefing_weekly"
    #: A quiet day's note: no edition, so every channel renders it as a plain notification.
    BRIEFING_NOTE = "briefing_note"
    #: One todo: its run's result, or what its health check found.
    TODO = "todo"
    #: A scheduled todo that used up its attempts.
    TODO_FAILED = "todo_failed"
    #: An event a todo watches fired.
    TODO_TRIGGER_FIRED = "todo_trigger_fired"
    #: The digest of todos left idle.
    DORMANT_TODOS = "dormant_todos"
    #: A reminder came due.
    REMINDER = "reminder"
    #: A workflow run finished; its result is in the conversation.
    WORKFLOW_COMPLETED = "workflow_completed"
    #: A workflow run errored or was stopped by a limit.
    WORKFLOW_FAILED = "workflow_failed"
    #: A workflow paused until the integrations it needs are connected.
    WORKFLOW_PAUSED = "workflow_paused"
    #: An integration's connection expired and paused the workflows using it.
    INTEGRATION_EXPIRED = "integration_expired"
    #: Connecting an integration set up its system workflows.
    SYSTEM_WORKFLOWS_PROVISIONED = "system_workflows_provisioned"
    #: The user's memory was seeded from past conversations.
    MEMORY_READY = "memory_ready"
    #: GAIA personalised itself from the user's Gmail.
    GMAIL_PERSONALIZED = "gmail_personalized"
    #: A gated action waits on the user's approval.
    APPROVAL = "approval"
    #: A run waits on the user's answer to its question.
    QUESTION = "question"
    #: Several things wait on the user, told as one message.
    ASKS = "asks"
    #: A step in the browser waits on the user.
    BROWSER_STEP = "browser_step"
    #: A brief failed every try.
    BRIEF_FAILED = "brief_failed"
    #: Results held for a brief that will not run, sent now.
    HELD_RESULTS = "held_results"
    #: Most of the month's allowance is used.
    ALLOWANCE_LOW = "allowance_low"
    #: The allowance is used up, so tracked todos wait.
    TODOS_PAUSED = "todos_paused"
    #: What GAIA chose to tell the user, or was asked to.
    AGENT_MESSAGE = "agent_message"


#: The kinds a brief's notification takes.
BriefNotificationKind = Literal[
    NotificationKind.BRIEFING_DAILY,
    NotificationKind.BRIEFING_WEEKLY,
    NotificationKind.BRIEFING_NOTE,
]

# The notification_id kind of an in-app notification the dev seed delivers, keyed by its title.
DEV_SEED_NOTIFICATION_KIND = "dev_seed"
