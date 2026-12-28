"""Constants for platform account linking (Discord, Slack, Telegram, WhatsApp, iMessage)."""

from datetime import timedelta
from enum import StrEnum


class Platform(StrEnum):
    """Supported platforms for account linking.

    Lives in the leaf constants module so models can read it without importing
    the linking service (a model importing a service is an import cycle).
    """

    DISCORD = "discord"
    SLACK = "slack"
    TELEGRAM = "telegram"
    WHATSAPP = "whatsapp"
    IMESSAGE = "imessage"

    @classmethod
    def is_valid(cls, platform: str) -> bool:
        """Check if platform is supported."""
        try:
            cls(platform)
            return True
        except ValueError:
            return False

    @classmethod
    def values(cls) -> list[str]:
        """Get list of all platform values."""
        return [p.value for p in cls]


# How long a Photon shared-pool registration may sit unlinked before the sweep
# releases it. Registering assigns the number a seat in the project's pool, so a
# user who never texts /auth would otherwise hold that seat forever.
IMESSAGE_PENDING_REGISTRATION_TTL = timedelta(hours=24)

# The rate-limit bucket the one-tap mint endpoint spends from; the route and
# config/rate_limits.py both read this constant rather than repeating the
# literal, since a key nothing spends from silently stops applying.
PLATFORM_LINK_CODE_FEATURE_KEY = "platform_link_code"


class LinkCodeOrigin(StrEnum):
    """Where a one-tap link code was minted, which decides what linking with it says."""

    ONBOARDING = "onboarding"
    SETTINGS = "settings"


#: What someone already using GAIA sends to link a chat app. Kept short: every character makes
#: the QR code that carries it finer and harder for a camera to read.
SETTINGS_HANDOFF_MESSAGE = "Connect GAIA"

#: Linked platform ids read per query when a bot asks for all of them.
LINKED_USERS_PAGE_SIZE = 500

# Why a link was refused with 409, carried in the error body. Both are
# resolvable conflicts but in opposite places: one on the platform side, the
# other on the user's own GAIA account (see platform_link_completion).
LINK_CONFLICT_PLATFORM_TAKEN = "platform_account_taken"
LINK_CONFLICT_ACCOUNT_HAS_OTHER = "account_has_other_platform_account"

# Platforms whose linked account has a DM chat the web app can open; Slack/Discord
# DMs are addressed through their workspace, so they are left out.
CHAT_LINK_PLATFORMS: frozenset[str] = frozenset(
    {Platform.TELEGRAM.value, Platform.WHATSAPP.value, Platform.IMESSAGE.value}
)

#: The ARQ task a brand-new chat link enqueues: GAIA's first hello on that platform.
DAY_ZERO_HELLO_TASK = "send_day_zero_hello"
#: While the user's first task runs in that chat the hello is held, looking again this often;
#: after the last hold it goes out anyway (20 x 30 s, about ten minutes).
DAY_ZERO_HELLO_HOLD_SECONDS = 30
DAY_ZERO_HELLO_MAX_HOLDS = 20
#: Each hold's job id: one chain per platform, so a duplicate enqueue only ever drops its own twin.
DAY_ZERO_HELLO_HELD_JOB_ID = "day_zero_hello:{user_id}:{platform}:held:{held}"

# The web page where chat apps are linked and unlinked; mirrors libs/shared/ts/src/constants/routes.ts.
LINKED_ACCOUNTS_SETTINGS_PATH = "/settings/linked-accounts"


def platform_callback_path(platform: str) -> str:
    """Return where a chat app's sign-in comes back; its connect link's cookie is scoped to it."""
    return f"/api/v1/platform-auth/{platform}/callback"
