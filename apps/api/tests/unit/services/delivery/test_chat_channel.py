"""Picking the ONE chat platform a proactive message lands on."""

from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

from pydantic import ValidationError
import pytest
from tests.helpers import last_await
import time_machine

from app.constants.notifications import (
    DEFAULT_CHAT_CHANNEL_PRIORITY,
    NotificationChannel,
)
from app.db.repositories.device_tokens import device_token_repository
from app.db.repositories.users import user_repository
from app.models.chat_models import ConversationSource
from app.models.device_token_models import PlatformType
from app.models.platform_models import PlatformLinkEntry
from app.models.user_models import UserDocument
from app.services.delivery import chat_channel
from app.services.delivery.chat_channel import (
    ChatChannel,
    InApp,
    Phone,
    ProactiveTarget,
    phone_replaces,
    phones_in_reach,
    pick_place,
    proactive_destination,
    proactive_surface,
    resolve_channel_priority,
    resolve_proactive_target,
)

USER_ID = "6acc0dac0cc0a00000000001"


def _link(platform: str, platform_user_id: str) -> PlatformLinkEntry:
    return PlatformLinkEntry(
        platform=platform,
        platformUserId=platform_user_id,
        username=None,
        displayName=None,
        connectedAt=None,
    )


LINKED: dict[str, PlatformLinkEntry] = {
    NotificationChannel.TELEGRAM: _link("telegram", "tg-1"),
    NotificationChannel.SLACK: _link("slack", "sl-1"),
}


def _now() -> int:
    return int(datetime.now(UTC).timestamp())


def _two_linked_user() -> UserDocument:
    """Telegram and Slack both linked and enabled, Slack first in the stored order."""
    return UserDocument.model_validate(
        {
            "email": "user@example.com",
            "id": USER_ID,
            "chat_channel_priority": [NotificationChannel.SLACK, NotificationChannel.TELEGRAM],
            "platform_links": {
                "telegram": {"id": "tg-1", "username": "a", "display_name": "A"},
                "slack": {"id": "sl-1", "username": "b", "display_name": "B"},
            },
            "notification_channel_prefs": {},
        }
    )


@pytest.fixture(autouse=True)
def phone() -> Iterator[AsyncMock]:
    """No phone of the user's has notifications on, unless a test says so."""
    with patch.object(
        device_token_repository, "list_active_since", AsyncMock(return_value=[])
    ) as reachable:
        yield reachable


def _pick(
    priority: Sequence[str],
    linked: dict[str, PlatformLinkEntry],
    preferences: dict[str, bool],
    *,
    phone: bool = False,
) -> ChatChannel | Phone | None:
    return pick_place(list(priority), linked, preferences, phone_reachable=phone)


class TestProactiveDestination:
    """The one mapping from a routing decision to the analytics properties every delivery event carries."""

    @pytest.mark.parametrize(
        ("target", "destination", "basis"),
        [
            (ChatChannel(ConversationSource.SLACK, "sl-1"), "chat_app", "priority"),
            (Phone(), "phone", "priority"),
            (InApp(), "in_app", "no_chat_app"),
            (None, None, None),
        ],
    )
    def test_names_the_kind_and_the_rule_that_chose_it(
        self, target: ProactiveTarget | None, destination: str | None, basis: str | None
    ) -> None:
        assert proactive_destination(target) == {
            "destination": destination,
            "destination_basis": basis,
        }


@pytest.mark.parametrize(
    ("target", "surface", "channel"),
    [
        (
            ChatChannel(ConversationSource.SLACK, "sl-1"),
            ConversationSource.SLACK,
            NotificationChannel.SLACK,
        ),
        (Phone(), ConversationSource.MOBILE, NotificationChannel.MOBILE),
        (InApp(), ConversationSource.WEB, NotificationChannel.INAPP),
    ],
)
def test_each_place_names_the_surface_it_is_read_on_and_the_channel_that_sends_there(
    target: ProactiveTarget, surface: ConversationSource, channel: NotificationChannel
) -> None:
    assert proactive_surface(target) is surface
    assert target.channel is channel


class TestResolveChannelPriority:
    def test_unset_falls_back_to_the_default_order(self) -> None:
        assert resolve_channel_priority(None) == list(DEFAULT_CHAT_CHANNEL_PRIORITY)

    def test_a_stored_order_that_places_the_phone_is_honoured(self) -> None:
        stored = [NotificationChannel.SLACK, NotificationChannel.MOBILE]

        assert resolve_channel_priority(stored) == stored

    def test_the_phone_leads_an_order_chosen_before_it_was_a_place(self) -> None:
        assert resolve_channel_priority(
            [NotificationChannel.SLACK, NotificationChannel.TELEGRAM]
        ) == [
            NotificationChannel.MOBILE,
            NotificationChannel.SLACK,
            NotificationChannel.TELEGRAM,
        ]

    def test_the_phone_leads_the_default_order(self) -> None:
        assert DEFAULT_CHAT_CHANNEL_PRIORITY[0] is NotificationChannel.MOBILE

    def test_unknown_platforms_are_dropped(self) -> None:
        # A hand-edited or legacy document must never route a message to a
        # channel the outbound queues do not have.
        assert resolve_channel_priority(["carrier_pigeon", NotificationChannel.SLACK]) == [
            NotificationChannel.MOBILE,
            NotificationChannel.SLACK,
        ]

    def test_an_all_unknown_list_falls_back_rather_than_silencing_the_user(self) -> None:
        assert resolve_channel_priority(["carrier_pigeon"]) == list(DEFAULT_CHAT_CHANNEL_PRIORITY)


class TestPickPlace:
    def test_a_phone_in_reach_wins_over_the_chat_apps_after_it(self) -> None:
        order = [NotificationChannel.MOBILE, NotificationChannel.SLACK]

        assert _pick(order, LINKED, {}, phone=True) == Phone()

    def test_a_chat_app_put_before_the_phone_wins(self) -> None:
        order = [NotificationChannel.SLACK, NotificationChannel.MOBILE]

        assert _pick(order, LINKED, {}, phone=True) == ChatChannel(ConversationSource.SLACK, "sl-1")

    def test_a_phone_out_of_reach_falls_through(self) -> None:
        order = [NotificationChannel.MOBILE, NotificationChannel.SLACK]

        assert _pick(order, LINKED, {}) == ChatChannel(ConversationSource.SLACK, "sl-1")

    def test_the_first_linked_platform_in_the_order_wins(self) -> None:
        picked = _pick([NotificationChannel.SLACK, NotificationChannel.TELEGRAM], LINKED, {})

        assert picked == ChatChannel(source=ConversationSource.SLACK, platform_user_id="sl-1")

    def test_an_unlinked_platform_at_the_top_falls_through(self) -> None:
        picked = _pick(
            list(DEFAULT_CHAT_CHANNEL_PRIORITY),
            {NotificationChannel.SLACK: LINKED[NotificationChannel.SLACK]},
            {},
        )

        assert picked == ChatChannel(ConversationSource.SLACK, "sl-1")

    def test_a_platform_switched_off_in_notification_settings_falls_through(self) -> None:
        picked = _pick(
            [NotificationChannel.TELEGRAM, NotificationChannel.SLACK],
            LINKED,
            {NotificationChannel.TELEGRAM: False},
        )

        assert picked == ChatChannel(ConversationSource.SLACK, "sl-1")

    def test_a_missing_preference_counts_as_enabled(self) -> None:
        picked = _pick([NotificationChannel.TELEGRAM], LINKED, {})

        assert picked == ChatChannel(ConversationSource.TELEGRAM, "tg-1")

    def test_a_link_without_an_account_id_falls_through(self) -> None:
        linked: dict[str, PlatformLinkEntry] = {
            NotificationChannel.TELEGRAM: _link("telegram", ""),
            NotificationChannel.SLACK: LINKED[NotificationChannel.SLACK],
        }
        picked = _pick([NotificationChannel.TELEGRAM, NotificationChannel.SLACK], linked, {})

        assert picked == ChatChannel(ConversationSource.SLACK, "sl-1")

    def test_an_integer_account_id_is_refused(self) -> None:
        with pytest.raises(ValidationError):
            UserDocument.model_validate(
                {
                    "email": "user@example.com",
                    "id": USER_ID,
                    "platform_links": {"telegram": {"id": 6222050155}},
                }
            )

    def test_nothing_usable_is_none_never_every_platform(self) -> None:
        assert _pick(list(DEFAULT_CHAT_CHANNEL_PRIORITY), {}, {}) is None
        assert (
            _pick(
                [NotificationChannel.DISCORD],
                {NotificationChannel.DISCORD: _link("discord", "d")},
                {NotificationChannel.DISCORD: False},
            )
            is None
        )


PHONE_FIRST = [NotificationChannel.MOBILE, NotificationChannel.SLACK, NotificationChannel.TELEGRAM]


class TestPhoneReplaces:
    @pytest.mark.parametrize(
        ("priority", "linked", "preferences", "replaced"),
        [
            pytest.param(PHONE_FIRST, LINKED, {}, "slack", id="the-first-app"),
            pytest.param(
                PHONE_FIRST, LINKED, {"slack": False}, "telegram", id="not-one-switched-off"
            ),
            pytest.param(PHONE_FIRST, {}, {}, None, id="no-chat-app"),
            pytest.param(
                [NotificationChannel.SLACK, NotificationChannel.MOBILE],
                LINKED,
                {},
                None,
                id="the-phone-is-lower",
            ),
        ],
    )
    def test_names_the_app_whose_messages_move_to_a_phone(
        self,
        priority: Sequence[str],
        linked: dict[str, PlatformLinkEntry],
        preferences: dict[str, bool],
        replaced: str | None,
    ) -> None:
        found = phone_replaces(list(priority), linked, preferences, phone_reachable=False)
        assert found == replaced

    def test_nothing_moves_when_another_phone_already_gets_them(self) -> None:
        assert phone_replaces(list(PHONE_FIRST), LINKED, {}, phone_reachable=True) is None


class TestPickPlaceRefusesNonBotSources:
    def test_a_linked_platform_that_is_not_a_bot_is_skipped(self) -> None:
        """The web is a conversation source but never a delivery channel."""
        assert _pick(["web"], {"web": _link("web", "1")}, {}) is None

    def test_an_unknown_platform_with_an_account_id_is_skipped(self) -> None:
        assert _pick(["pager"], {"pager": _link("pager", "1")}, {}) is None


class TestChannelFor:
    def test_the_named_platform_is_reached_whatever_the_order_says(self) -> None:
        """Slack leads this user's order; a send already decided for Telegram still goes there."""
        channel = chat_channel.channel_for(_two_linked_user(), ConversationSource.TELEGRAM)

        assert channel is not None
        assert (channel.source, channel.platform_user_id) == (ConversationSource.TELEGRAM, "tg-1")

    def test_a_platform_the_user_never_linked_has_no_channel(self) -> None:
        assert chat_channel.channel_for(_two_linked_user(), ConversationSource.DISCORD) is None


async def test_phones_can_be_asked_for_by_platform(phone: AsyncMock) -> None:
    phone.return_value = ["ExponentPushToken[a]"]

    assert await phones_in_reach(USER_ID, platform=PlatformType.IOS) == ["ExponentPushToken[a]"]

    assert last_await(phone).kwargs == {"platform": PlatformType.IOS}


class TestResolveProactiveTarget:
    async def test_reads_order_links_and_preferences_off_one_document(self) -> None:
        user = UserDocument.model_validate(
            {
                "email": "user@example.com",
                "id": USER_ID,
                "chat_channel_priority": [NotificationChannel.SLACK, NotificationChannel.TELEGRAM],
                "platform_links": {
                    "telegram": {"id": "tg-1", "username": "a", "display_name": "A"},
                    "slack": {"id": "sl-1", "username": "b", "display_name": "B"},
                },
                "notification_channel_prefs": {"slack": False},
            }
        )
        with patch.object(user_repository, "get", AsyncMock(return_value=user)) as read:
            picked = await resolve_proactive_target(USER_ID)

        read.assert_awaited_once_with(USER_ID)
        assert picked == ChatChannel(source=ConversationSource.TELEGRAM, platform_user_id="tg-1")

    async def test_the_users_stored_order_overrides_the_default_order(self) -> None:
        # Both platforms are linked and enabled, so only the stored order can
        # decide: reading the default instead would silently land the message
        # on telegram (the first default entry).
        with patch.object(user_repository, "get", AsyncMock(return_value=_two_linked_user())):
            picked = await resolve_proactive_target(USER_ID)

        assert picked == ChatChannel(source=ConversationSource.SLACK, platform_user_id="sl-1")

    async def test_an_unknown_user_has_no_chat_app(self) -> None:
        with patch.object(user_repository, "get", AsyncMock(return_value=None)):
            assert await resolve_proactive_target(USER_ID) == InApp()

    async def test_a_user_with_nothing_linked_has_no_chat_app(self) -> None:
        user = UserDocument.model_validate({"email": "user@example.com", "id": USER_ID})
        with patch.object(user_repository, "get", AsyncMock(return_value=user)):
            assert await resolve_proactive_target(USER_ID) == InApp()

    @time_machine.travel(datetime(2026, 12, 23, 12, 0, tzinfo=UTC), tick=False)
    async def test_a_phone_seen_in_the_last_month_is_where_the_user_is_reached(
        self, phone: AsyncMock
    ) -> None:
        phone.return_value = ["ExponentPushToken[a]"]
        with patch.object(user_repository, "get", AsyncMock(return_value=_two_linked_user())):
            assert await resolve_proactive_target(USER_ID) == Phone()

        phone.assert_awaited_once_with(
            USER_ID, datetime.now(UTC) - timedelta(days=30), platform=None
        )

    async def test_passing_over_the_phone_finds_the_first_chat_app(self, phone: AsyncMock) -> None:
        phone.return_value = ["ExponentPushToken[a]"]
        with patch.object(user_repository, "get", AsyncMock(return_value=_two_linked_user())):
            picked = await resolve_proactive_target(USER_ID, skip_phone=True)

        assert picked == ChatChannel(source=ConversationSource.SLACK, platform_user_id="sl-1")
