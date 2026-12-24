"""What each kind of notification does on a phone: how loud it is, what it opens, and which buttons it has.

The one table of it. How urgent a message is comes from its ProactiveMessageClass, not from
here: a reminder set for now, an urgent result and an ask that lapses always interrupt.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from app.constants.notifications import NotificationKind


class Loudness(StrEnum):
    """How a push arrives, as iOS names its interruption levels."""

    #: Sound, and through a Focus.
    INTERRUPT = "time-sensitive"
    #: Sound and a banner.
    BUZZ = "active"
    #: Into the list, with no sound and a dark screen.
    QUIET = "passive"


class PushScreen(StrEnum):
    """What a tap on the push opens in the app."""

    CHAT = "chat"
    CONNECTED_APPS = "connected_apps"
    USAGE = "usage"
    MEMORIES = "memories"
    #: The live browser its link names.
    BROWSER = "browser"


class PushCategory(StrEnum):
    """The set of buttons a push shows; the app registers one per value."""

    APPROVAL = "approval"
    REMINDER = "reminder"
    REPLY = "reply"
    #: No buttons, only the words iOS shows while previews are hidden.
    PLAIN = "plain"


class PushChannel(StrEnum):
    """The Android notification channel; what one does can never change, so a change needs a new id."""

    URGENT = "urgent-1"
    ASKS = "asks-1"
    MESSAGES = "messages-1"
    QUIET = "quiet-1"


class ChatNews(StrEnum):
    """News of a chat in GAIA's own apps, which is no notification: the chat itself keeps it."""

    REPLY = "chat_reply"
    REPLY_FAILED = "chat_reply_failed"


#: What a push is about.
PushKind = NotificationKind | ChatNews


@dataclass(frozen=True, slots=True)
class PushPolicy:
    """One kind's behaviour on a phone."""

    loudness: Loudness = Loudness.BUZZ
    opens: PushScreen = PushScreen.CHAT
    category: PushCategory = PushCategory.REPLY
    #: The chat list already has a chat that says this, so the phone's standing chat need not.
    in_own_chat: bool = False
    #: GAIA's work waits on the user's answer.
    asks: bool = False


PUSH_POLICY: Final[Mapping[PushKind, PushPolicy]] = {
    NotificationKind.REMINDER: PushPolicy(category=PushCategory.REMINDER),
    NotificationKind.APPROVAL: PushPolicy(
        category=PushCategory.APPROVAL, in_own_chat=True, asks=True
    ),
    NotificationKind.QUESTION: PushPolicy(in_own_chat=True, asks=True),
    NotificationKind.ASKS: PushPolicy(asks=True),
    NotificationKind.BROWSER_STEP: PushPolicy(
        opens=PushScreen.BROWSER, category=PushCategory.PLAIN
    ),
    NotificationKind.BRIEFING_DAILY: PushPolicy(in_own_chat=True),
    NotificationKind.BRIEFING_WEEKLY: PushPolicy(in_own_chat=True),
    NotificationKind.BRIEFING_NOTE: PushPolicy(Loudness.QUIET, in_own_chat=True),
    NotificationKind.BRIEF_FAILED: PushPolicy(Loudness.QUIET, category=PushCategory.PLAIN),
    NotificationKind.HELD_RESULTS: PushPolicy(),
    NotificationKind.TODO: PushPolicy(),
    NotificationKind.TODO_FAILED: PushPolicy(),
    NotificationKind.TODO_TRIGGER_FIRED: PushPolicy(),
    NotificationKind.DORMANT_TODOS: PushPolicy(Loudness.QUIET),
    NotificationKind.WORKFLOW_COMPLETED: PushPolicy(in_own_chat=True),
    NotificationKind.WORKFLOW_FAILED: PushPolicy(category=PushCategory.PLAIN),
    NotificationKind.WORKFLOW_PAUSED: PushPolicy(
        opens=PushScreen.CONNECTED_APPS, category=PushCategory.PLAIN
    ),
    NotificationKind.INTEGRATION_EXPIRED: PushPolicy(
        opens=PushScreen.CONNECTED_APPS, category=PushCategory.PLAIN
    ),
    NotificationKind.SYSTEM_WORKFLOWS_PROVISIONED: PushPolicy(
        Loudness.QUIET, category=PushCategory.PLAIN
    ),
    NotificationKind.MEMORY_READY: PushPolicy(
        Loudness.QUIET, PushScreen.MEMORIES, PushCategory.PLAIN
    ),
    NotificationKind.GMAIL_PERSONALIZED: PushPolicy(
        Loudness.QUIET, PushScreen.MEMORIES, PushCategory.PLAIN
    ),
    NotificationKind.ALLOWANCE_LOW: PushPolicy(
        Loudness.QUIET, PushScreen.USAGE, PushCategory.PLAIN
    ),
    NotificationKind.TODOS_PAUSED: PushPolicy(opens=PushScreen.USAGE, category=PushCategory.PLAIN),
    NotificationKind.AGENT_MESSAGE: PushPolicy(),
    ChatNews.REPLY: PushPolicy(in_own_chat=True),
    ChatNews.REPLY_FAILED: PushPolicy(category=PushCategory.PLAIN, in_own_chat=True),
}
