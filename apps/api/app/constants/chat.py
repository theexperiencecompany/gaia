"""Chat constants."""

from datetime import timedelta
from enum import StrEnum
from typing import Final

from shared.py.analytics.catalog.attribution import EntrySurface

# Sized so small files (images, short PDFs) come through in full; only large
# multi-page summaries truncate, with the full text in the `<file>.summary.md` sidecar.


#: The longest message one chat turn takes, on every surface that sends one.
CHAT_MESSAGE_MAX_CHARS = 32768

#: tool_data entry a subagent's streamed work is grouped under (mirrored as
#: SUBAGENT_GROUP_TOOL_NAME in @gaia/shared/chat).
SUBAGENT_GROUP_TOOL_NAME = "subagent_group"
#: Cards whose calls in one item render as one card holding every call's data.
GROUPED_TOOL_CARDS = frozenset(
    {
        "approval_request",
        "search_results",
        "reddit_data",
        "integration_connection_required",
        "integration_list_data",
        "device_approval_required",
        "rate_limit_data",
        "email_fetch_data",
        "email_compose_data",
        "email_sent_data",
        "artifact_data",
        "memory_data",
        "browser_task_data",
    }
)


#: The web app's path to one conversation.
CONVERSATION_PATH = "/c/{conversation_id}"


class TemporaryChat(StrEnum):
    """A chat GAIA never learns from and deletes when it ends, by whether it may read the user's memories."""

    WITHOUT_MEMORY = "without_memory"
    WITH_MEMORY = "with_memory"


class TemporarySend(StrEnum):
    """What a message asks of a temporary chat: open one, or go on in the one it names."""

    WITHOUT_MEMORY = "without_memory"
    WITH_MEMORY = "with_memory"
    CONTINUE = "continue"

    @property
    def opens(self) -> TemporaryChat | None:
        """Return the chat this send opens when it is missing; None when it may only continue one."""
        return None if self is TemporarySend.CONTINUE else TemporaryChat(self.value)


#: A temporary chat nobody has written in for this long is over, as if its user had ended it.
TEMPORARY_CHAT_IDLE: Final = timedelta(hours=1)
#: The temporary chats one run of the cron ends.
TEMPORARY_CHAT_BATCH: Final = 100
#: The origin of the notice that says a chat app's temporary chat is over.
TEMPORARY_CHAT_ORIGIN: Final = "temporary_chat"
#: A temporary chat's title, which is never made from what was said in it.
TEMPORARY_CHAT_TITLE: Final = "Temporary chat"


class ConversationSource(StrEnum):
    """Client or channel a conversation originated from."""

    WEB = "web"
    MOBILE = "mobile"
    DESKTOP = "desktop"
    TELEGRAM = "telegram"
    DISCORD = "discord"
    SLACK = "slack"
    WHATSAPP = "whatsapp"
    IMESSAGE = "imessage"
    #: A turn spoken on a voice call; its reply is read aloud.
    VOICE = "voice"
    #: A turn an outside AI app sends over MCP; its reply is read by that app's model.
    MCP = "mcp"
    WORKFLOW_SYSTEM = "workflow_system"
    BACKGROUND = "background"

    @classmethod
    def coerce(cls, value: "ConversationSource | str | None") -> "ConversationSource | None":
        """Parse a raw source value (e.g. a stored string) into the enum.

        Returns None for blank or unrecognised values so callers can compare on
        enum members instead of raw strings.
        """
        try:
            return cls(value)
        except ValueError:
            return None

    @property
    def display_name(self) -> str:
        """How this channel is spelled in user-facing copy and in prompts.

        value.capitalize() is wrong for half of these ("Whatsapp", "Imessage"),
        so the ones with real casing are named explicitly.
        """
        return _SOURCE_DISPLAY_NAMES.get(self, self.value.capitalize())

    @property
    def entry_surface(self) -> EntrySurface:
        """The surface analytics attributes a turn from this source to."""
        return _ENTRY_SURFACES[self]


#: Only the channels whose brand casing differs from value.capitalize().
_SOURCE_DISPLAY_NAMES: dict["ConversationSource", str] = {
    ConversationSource.WHATSAPP: "WhatsApp",
    ConversationSource.IMESSAGE: "iMessage",
    ConversationSource.MCP: "MCP",
}


#: A conversation's description until its title is written.
UNTITLED_CONVERSATION: Final = "New Chat"


class SourceCategory(StrEnum):
    """Generalized origin of a graph invocation.

    Coarser than ConversationSource: every channel rolls up to one of these so
    traces and tools branch on origin without enumerating every platform.
    """

    BG = "bg"  # work no GAIA client follows: workflows, scheduled todos, sweeps, MCP turns
    UI = "ui"  # first-party clients (web, mobile, desktop)
    BOT = "bot"  # messaging-platform bots (whatsapp, telegram, discord, slack)

    @classmethod
    def from_source(cls, source: "ConversationSource | str | None") -> "SourceCategory":
        """Map a specific ConversationSource to its category.

        Unknown or unset sources fall back to BG, as does MCP.
        """
        channel = ConversationSource.coerce(source)
        if channel in UI_SOURCES:
            return cls.UI
        if channel in BOT_CONVERSATION_SOURCES:
            return cls.BOT
        return cls.BG


# Which channels belong to each category, and the single source of truth for
# "which sources are messaging-platform bots" — used by delivery routing and the
# web conversation-list filter. Members are enums, so comparisons never use str.
UI_SOURCES: frozenset[ConversationSource] = frozenset(
    {
        ConversationSource.WEB,
        ConversationSource.MOBILE,
        ConversationSource.DESKTOP,
        ConversationSource.VOICE,
    }
)
BOT_CONVERSATION_SOURCES: frozenset[ConversationSource] = frozenset(
    {
        ConversationSource.WHATSAPP,
        ConversationSource.TELEGRAM,
        ConversationSource.DISCORD,
        ConversationSource.SLACK,
        ConversationSource.IMESSAGE,
    }
)

#: Cards every chat app posts whole beside the reply (libs/shared/ts/src/bots/cards); the rest it draws in part or not at all.
CHAT_APP_WHOLE_CARDS: frozenset[str] = frozenset({"email_compose_data"})

#: Sources whose reply is heard or relayed by another model, so no card renders and no reaction shows.
UNRENDERED_SOURCES: frozenset[ConversationSource] = frozenset(
    {ConversationSource.VOICE, ConversationSource.MCP}
)

USER_CHAT_SOURCES: frozenset[ConversationSource] = (
    UI_SOURCES | BOT_CONVERSATION_SOURCES | {ConversationSource.MCP}
)

_ENTRY_SURFACES: dict[ConversationSource, EntrySurface] = {
    ConversationSource.WEB: EntrySurface.WEB,
    ConversationSource.MOBILE: EntrySurface.MOBILE,
    ConversationSource.DESKTOP: EntrySurface.DESKTOP,
    ConversationSource.VOICE: EntrySurface.VOICE,
    ConversationSource.MCP: EntrySurface.MCP,
    ConversationSource.WORKFLOW_SYSTEM: EntrySurface.WEB,
    ConversationSource.BACKGROUND: EntrySurface.WEB,
    **dict.fromkeys(BOT_CONVERSATION_SOURCES, EntrySurface.BOT),
}

# Max characters of an uploaded file's summary inlined into the turn context.
# Small files (images, short PDFs) come through in full; only large multi-page
# summaries truncate, with the full text in the <file>.summary.md sidecar.
UPLOADED_FILE_INLINE_SUMMARY_MAX_CHARS = 4000

# Upper bound for a single incoming chat message, rejected at the request
# boundary. Generous on purpose: the web composer converts pastes over ~10k
# chars into .txt attachments, so normal traffic never gets near this.
MAX_MESSAGE_LENGTH = 50_000

# Conditional head writes lost to a concurrent append before one gives up loudly.
CONVERSATION_APPEND_MAX_ATTEMPTS = 64
CONVERSATION_APPEND_JITTER_SECONDS = 0.004

# The newest entries a whole-conversation read (get, sync, recent) returns: the
# window clients saw when the old build capped every thread at 600 messages.
CONVERSATION_READ_LIMIT = 600

# Messages and conversation titles a search returns, newest first.
SEARCH_RESULT_LIMIT = 50

# A batch sync names at most this many conversations, and reads this many pages at once.
SYNC_MAX_CONVERSATIONS = 500
SYNC_PAGE_READ_CONCURRENCY = 8

# The tool_data card a session artifact rides on: written by the coding tools, read off the reply.
ARTIFACT_CARD = "artifact_data"
# The tool_data card a tool call, or the thinking between calls, shows on.
TOOL_CALLS_CARD = "tool_calls_data"
# The card that asks the user to connect an integration; the task resumes once they do.
INTEGRATION_CONNECTION_CARD = "integration_connection_required"
# Cards the reply introduces, so a client draws them after its text instead of before it.
CARDS_AFTER_TEXT = frozenset({INTEGRATION_CONNECTION_CARD})
# The tool_data card take_screenshot shows the captured screen on.
SCREENSHOT_CARD = "screenshot_data"

# No real reply opens with this many empty bubbles; past it a reply that is still
# only breaks is a runaway (3,998 of them, ~100 s, in production) and is stopped.
MAX_LEADING_MESSAGE_BREAKS = 8

# Shown to the model, never stored, on the retry of an empty completion: the
# history may hold the empty replies it is copying.
EMPTY_COMPLETION_RETRY_NOTICE = (
    "[System notice: your previous attempt at this reply produced no visible text. "
    "Reply to the conversation in words.]"
)
