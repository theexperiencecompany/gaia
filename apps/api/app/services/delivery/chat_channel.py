"""The one place a proactive message goes: the user's first usable phone or chat app, else the GAIA app.

A message GAIA sends on its own initiative (a workflow result, a fired
reminder, a notification that names no channel) belongs in one place, not on
every platform the user ever linked: fanning it out is the triple-delivery
bug, and the user reads it once anyway. This module owns that single choice:
the first in their priority order that is usable, else the GAIA app. A chat app is
usable while linked and left enabled in notification settings, the phone while one
has its notifications on. Where the user last wrote does not
move it. Every proactive send path resolves its target here and nowhere else.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from app.constants.notifications import (
    DEFAULT_CHAT_CHANNEL_PRIORITY,
    PHONE_REACHABLE_FOR,
    NotificationChannel,
)
from app.db.repositories.device_tokens import device_token_repository
from app.db.repositories.users import user_repository
from app.models.chat_channel_models import CHAT_CHANNEL_VALUES, ChatChannelOrder
from app.models.chat_models import BOT_CONVERSATION_SOURCES, ConversationSource
from app.models.device_token_models import PlatformType
from app.models.platform_models import PlatformLinkEntry
from app.models.user_models import UserDocument
from app.services.analytics_service import capture
from app.services.notification.channel_preferences import normalize_channel_preferences
from app.services.platform_link_service import linked_platforms_of
from shared.py.analytics import UserId
from shared.py.analytics.catalog.delivery import ProactiveDestination
from shared.py.analytics.catalog.settings import SettingsChatChannelPriorityUpdated

#: The places a priority list may contain; a stored document naming anything else
#: is filtered out here.
VALID_CHAT_PLATFORMS: frozenset[str] = CHAT_CHANNEL_VALUES


def resolve_channel_priority(stored: Sequence[str] | None) -> list[str]:
    """Return the user's stored chat-channel priority, or the default order.

    Unknown entries are dropped; a list that is empty after cleaning falls back
    to the default rather than resolving to "no channel", because an unusable
    stored value is a data problem, not a user preference for silence. An order that
    does not place the phone was chosen before it was a place, so the phone leads it.
    """
    if stored is not None:
        cleaned = [p for p in stored if p in VALID_CHAT_PLATFORMS]
        if cleaned:
            placed = NotificationChannel.MOBILE in cleaned
            return cleaned if placed else [NotificationChannel.MOBILE, *cleaned]
    return list(DEFAULT_CHAT_CHANNEL_PRIORITY)


async def set_chat_channel_priority(user_id: str, priority: Sequence[str]) -> None:
    """Store a new order and report the change (platform names only, no content)."""
    await user_repository.set_chat_channel_priority(user_id, list(priority))
    capture(
        UserId(user_id),
        SettingsChatChannelPriorityUpdated(first=priority[0], count=len(priority)),
    )


def bot_chat_address(source: ConversationSource, user_id: str) -> str:
    """Name the user's own chat on a bot platform, where a reply to anything GAIA sent there arrives."""
    return f"{source.value}:{user_id}"


@dataclass(frozen=True, slots=True)
class ChatChannel:
    """The platform a proactive message goes to, and the account it reaches."""

    source: ConversationSource
    platform_user_id: str

    @property
    def channel(self) -> NotificationChannel:
        """The notification channel that sends there."""
        return NotificationChannel(self.source.value)


@dataclass(frozen=True, slots=True)
class Phone:
    """The GAIA app on the user's phones, which a push reaches."""

    @property
    def channel(self) -> NotificationChannel:
        """The notification channel that sends there."""
        return NotificationChannel.MOBILE


@dataclass(frozen=True, slots=True)
class InApp:
    """A proactive message that stays in the GAIA app because no phone or chat app is usable."""

    @property
    def channel(self) -> NotificationChannel:
        """The notification channel that keeps it."""
        return NotificationChannel.INAPP


ProactiveTarget = ChatChannel | Phone | InApp


def proactive_surface(target: ProactiveTarget) -> ConversationSource:
    """Return the surface a proactive message is read on: its chat app or the phone, else the web app."""
    match target:
        case ChatChannel(source=source):
            return source
        case Phone():
            return ConversationSource.MOBILE
        case InApp():
            return ConversationSource.WEB


def proactive_destination(target: ProactiveTarget | None) -> ProactiveDestination:
    """Return the analytics properties naming where target sends a proactive message; None is unresolved."""
    if target is None:
        return {"destination": None, "destination_basis": None}
    match target:
        case ChatChannel():
            return {"destination": "chat_app", "destination_basis": "priority"}
        case Phone():
            return {"destination": "phone", "destination_basis": "priority"}
        case InApp():
            return {"destination": "in_app", "destination_basis": "no_chat_app"}


def _reachable(platform: str, linked: Mapping[str, PlatformLinkEntry]) -> ChatChannel | None:
    """Return the user's account on platform when it is a linked bot platform with an account id."""
    entry: PlatformLinkEntry | None = linked.get(platform)
    if entry is None:
        return None
    source = ConversationSource.coerce(platform)
    platform_user_id = entry.get("platformUserId")
    if source is None or source not in BOT_CONVERSATION_SOURCES or not platform_user_id:
        return None
    return ChatChannel(source=source, platform_user_id=str(platform_user_id))


def pick_place(
    priority: list[str],
    linked: Mapping[str, PlatformLinkEntry],
    preferences: Mapping[str, bool],
    *,
    phone_reachable: bool,
) -> ChatChannel | Phone | None:
    """Return the first place in priority that is usable: a phone in reach, or a linked and enabled platform.

    Pure so the ordering rules are provable without a database. A platform
    the user switched off, or linked without an account id (legacy row), is
    skipped and falls through to the next. None means no place is usable.
    """
    for platform in dict.fromkeys(priority):
        if platform == NotificationChannel.MOBILE:
            if phone_reachable:
                return Phone()
            continue
        if not preferences.get(platform, True):
            continue
        channel = _reachable(platform, linked)
        if channel is not None:
            return channel
    return None


def phone_replaces(
    priority: list[str],
    linked: Mapping[str, PlatformLinkEntry],
    preferences: Mapping[str, bool],
    *,
    phone_reachable: bool,
) -> ConversationSource | None:
    """Return the chat app the user is reached on now and would not be once a phone is in reach."""
    now = pick_place(priority, linked, preferences, phone_reachable=phone_reachable)
    then = pick_place(priority, linked, preferences, phone_reachable=True)
    return now.source if isinstance(now, ChatChannel) and isinstance(then, Phone) else None


def channel_for(user: UserDocument, source: ConversationSource) -> ChatChannel | None:
    """Return the user's account on this one platform, whatever their order and preferences say.

    For a send whose platform is already decided (a notification routed to it, the
    hello for the platform just linked); None when it is not linked or has no account id.
    """
    return _reachable(source.value, linked_platforms_of(user))


async def phones_in_reach(user_id: str, *, platform: PlatformType | None = None) -> list[str]:
    """Return the push tokens of the user's phones (on one platform) that have notifications on and opened the app lately."""
    return await device_token_repository.list_active_since(
        user_id, datetime.now(UTC) - PHONE_REACHABLE_FOR, platform=platform
    )


async def is_phone_reachable(user_id: str) -> bool:
    """Whether the user has a phone in reach."""
    return bool(await phones_in_reach(user_id))


async def read_channel_order(user_id: str) -> ChatChannelOrder:
    """Return the order the settings show, the user's own or the default, and what a phone changes in it."""
    user = await user_repository.get(user_id)
    priority = resolve_channel_priority(user.chat_channel_priority if user else None)
    reachable = await is_phone_reachable(user_id)
    replaced = phone_replaces(
        priority,
        linked_platforms_of(user) if user else {},
        normalize_channel_preferences(user.notification_channel_prefs if user else None),
        phone_reachable=reachable,
    )
    # Validated, not cast: the stored strings are checked against the ChatChannel
    # set the same way a request body is.
    return ChatChannelOrder.model_validate(
        {
            "priority": priority,
            "phone_reachable": reachable,
            "phone_replaces": replaced.value if replaced else None,
        }
    )


async def resolve_proactive_target(user_id: str, *, skip_phone: bool = False) -> ProactiveTarget:
    """Return the one place a proactive message for user_id goes; skip_phone passes over a phone that cannot take it."""
    user = await user_repository.get(user_id)
    if user is None:
        return InApp()
    return (
        pick_place(
            resolve_channel_priority(user.chat_channel_priority),
            linked_platforms_of(user),
            normalize_channel_preferences(user.notification_channel_prefs),
            phone_reachable=not skip_phone and await is_phone_reachable(user_id),
        )
        or InApp()
    )
