"""Unit tests for PlatformLinkService.

The service now delegates persistence to user_repository (link/unlink/lookup
behaviour against real Postgres is covered by the UserRepository contract tests).
These tests mock the repository singleton and cover the service's own logic:
conflict detection, profile assembly, the user document it returns to bot consumers,
and the get_linked_platforms filtering.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, call, patch

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from app.config.settings import settings
from app.constants.platform_links import IMESSAGE_PENDING_REGISTRATION_TTL, Platform
from app.models.oauth_models import ConnectStart
from app.models.payment_models import PlanType
from app.models.platform_models import (
    DisconnectPlatformResponse,
    InitiatePlatformConnectResponse,
    PendingPlatformRegistrationDocument,
)
from app.models.user_models import AuthenticatedUser, UserDocument
from app.services.photon.photon_client import PhotonUser
from app.services.platform_link_service import (
    PlatformLinkService,
    disconnect_platform_account,
    open_platform_chat,
    platform_requires_upgrade,
    reap_abandoned_imessage_registrations,
    register_pending_imessage_number,
    start_platform_connect,
)
from app.utils.errors import AppError, create_error
from app.utils.log_identifiers import hash_platform_user_id
from app.workers.queue import TRACE_ID_KWARG
from shared.py.analytics.catalog.integrations import IntegrationDisconnected
from shared.py.ids import new_object_id
from shared.py.wide_events import get_trace_id, log, log_context
from tests.helpers import at, last_await, unchecked


def _user(**fields) -> UserDocument:
    return UserDocument.model_validate({"email": "test@example.com", **fields})


@pytest.fixture
def mock_repo():
    with patch("app.services.platform_link_service.user_repository") as repo:
        repo.get_by_platform_id = AsyncMock(return_value=None)
        repo.get = AsyncMock(return_value=None)
        repo.link_platform = AsyncMock()
        repo.unlink_platform = AsyncMock()
        repo.list_platform_user_ids = AsyncMock(return_value=[])
        yield repo


@pytest.fixture
def sample_user_id():
    return new_object_id()


class _FakeArqPool:
    """ARQ pool stand-in that records enqueue_job exactly as it was called."""

    def __init__(self):
        self.jobs: list[tuple] = []
        self.job_kwargs: list[dict] = []

    async def enqueue_job(self, *args, **kwargs):
        # ARQ's dedup contract: a job id that is already queued, running or
        # holding a result enqueues nothing and returns None.
        job_id = kwargs.get("_job_id")
        if job_id is not None and any(k.get("_job_id") == job_id for k in self.job_kwargs):
            return None
        self.jobs.append(args)
        self.job_kwargs.append(kwargs)
        return object()


@pytest.fixture(autouse=True)
def day_zero_pool():
    pool = _FakeArqPool()
    with patch(
        "app.services.platform_link_service.RedisPoolManager.get_pool",
        AsyncMock(return_value=pool),
    ):
        yield pool


def _link_to_another_account(repo, number: str) -> None:
    other = _user(id="6812f0b3c9a14e2b7d5a91cc", platform_links={"imessage": {"id": number}})

    def owner_of(platform: str, platform_user_id: str) -> UserDocument | None:
        return other if (platform, platform_user_id) == ("imessage", number) else None

    repo.get_by_platform_id = AsyncMock(side_effect=owner_of)


NOW = datetime(2026, 8, 15, 12, 0, tzinfo=UTC)


def _pending(
    user_id: str, phone: str, created_at: datetime = NOW
) -> PendingPlatformRegistrationDocument:
    return PendingPlatformRegistrationDocument(
        id="261f9bdc35b413ccde88b69f",
        user_id=user_id,
        platform=Platform.IMESSAGE,
        platform_user_id=phone,
        created_at=created_at,
    )


@pytest.fixture(autouse=True)
def mock_pending_repo(sample_user_id):
    """Keep the user's pending numbers in repo.numbers, in the order they were recorded."""
    numbers: list[str] = []

    def record(*, platform_user_id: str, **_: object) -> PendingPlatformRegistrationDocument:
        if platform_user_id not in numbers:
            numbers.append(platform_user_id)
        return _pending(sample_user_id, platform_user_id)

    def list_for_user(user_id: str, platform: str) -> list[PendingPlatformRegistrationDocument]:
        mine = (user_id, platform) == (sample_user_id, "imessage")
        return [_pending(user_id, number) for number in numbers] if mine else []

    def delete(platform: str, number: str) -> int:
        if platform != "imessage" or number not in numbers:
            return 0
        numbers.remove(number)
        return 1

    with patch(
        "app.services.platform_link_service.pending_platform_registration_repository"
    ) as repo:
        repo.numbers = numbers
        repo.record = AsyncMock(side_effect=record)
        repo.list_for_user = AsyncMock(side_effect=list_for_user)
        repo.find_older_than = AsyncMock(return_value=[])
        repo.delete_for_user = AsyncMock(return_value=0)
        repo.delete_by_platform_user_id = AsyncMock(side_effect=delete)
        yield repo


@pytest.fixture(autouse=True)
def mock_bot_session_repo():
    with patch("app.services.platform_link_service.bot_session_repository") as repo:
        repo.delete_for_platform_user = AsyncMock(return_value=0)
        yield repo


def _photon_down() -> AppError:
    return create_error(
        message="Could not disconnect your number from iMessage",
        why="Photon returned HTTP 500 for DELETE /users/pu-1/",
        status_code=502,
    )


class TestPlatform:
    def test_is_valid_known_platform(self):
        assert all(Platform.is_valid(p) for p in ("discord", "slack", "telegram", "whatsapp"))

    def test_is_valid_unknown_platform(self):
        assert Platform.is_valid("twitch") is False
        assert Platform.is_valid("") is False

    def test_values_returns_all_platforms(self):
        assert set(Platform.values()) == {"discord", "imessage", "slack", "telegram", "whatsapp"}


class TestPlatformRequiresUpgrade:
    async def test_premium_platform_is_free_to_link_where_plans_are_not_enforced(
        self, sample_user_id, monkeypatch
    ):
        """Regression: self-host (no plans to buy) paywalled iMessage for every user."""
        from app.config.settings import settings

        monkeypatch.setattr(settings, "ENV", "selfhost")
        unreachable = AsyncMock(side_effect=AssertionError("no plan store without plans"))
        with (
            patch("app.services.payments.payment_service.redis_cache.get", unreachable),
            patch(
                "app.services.payments.payment_service.subscription_repository.get_active_for_user",
                unreachable,
            ),
        ):
            assert await platform_requires_upgrade(sample_user_id, Platform.IMESSAGE.value) is False


class TestEnsureLinkable:
    async def test_checks_exactly_this_platform_account_and_this_user(
        self, mock_repo, sample_user_id
    ):
        mock_repo.get.return_value = _user(id=sample_user_id, platform_links={})

        await PlatformLinkService.ensure_linkable(sample_user_id, "discord", "discord456")

        mock_repo.get_by_platform_id.assert_awaited_once_with("discord", "discord456")
        mock_repo.get.assert_awaited_once_with(sample_user_id)

    async def test_the_owner_relinking_the_same_account_is_no_conflict(
        self, mock_repo, sample_user_id
    ):
        owner = _user(id=sample_user_id, platform_links={"discord": {"id": "discord456"}})
        mock_repo.get_by_platform_id.return_value = owner
        mock_repo.get.return_value = owner
        mock_repo.link_platform.return_value = owner

        result = await PlatformLinkService.link_account(sample_user_id, "discord", "discord456")

        assert result.is_new_link is False


class TestLinkAccount:
    async def test_link_new_account(self, mock_repo, sample_user_id):
        mock_repo.get.return_value = _user(id=sample_user_id, platform_links={})
        mock_repo.link_platform.return_value = _user(id=sample_user_id)

        result = await PlatformLinkService.link_account(sample_user_id, "discord", "discord456")

        assert result.status == "linked"
        assert result.platform_user_id == "discord456"
        assert result.is_new_link is True
        assert datetime.fromisoformat(result.connected_at).utcoffset() == timedelta(0)
        connected_at = mock_repo.link_platform.call_args[0][3]
        assert connected_at.utcoffset() == timedelta(0)

    async def test_link_with_profile_builds_link_value(self, mock_repo, sample_user_id):
        mock_repo.get.return_value = _user(id=sample_user_id, platform_links={})
        mock_repo.link_platform.return_value = _user(id=sample_user_id)

        await PlatformLinkService.link_account(
            sample_user_id,
            "discord",
            "discord456",
            profile={"username": "TestUser#1234", "display_name": "Test User"},
        )

        _, kwargs_platform, link_value, _connected = mock_repo.link_platform.call_args[0]
        assert kwargs_platform == "discord"
        assert link_value == {
            "id": "discord456",
            "username": "TestUser#1234",
            "display_name": "Test User",
        }

    async def test_raises_on_empty_platform_user_id(self, mock_repo, sample_user_id):
        with pytest.raises(ValueError, match="platform_user_id must not be empty"):
            await PlatformLinkService.link_account(sample_user_id, "discord", "  ")

    async def test_raises_when_linked_to_other_user(self, mock_repo, sample_user_id):
        mock_repo.get_by_platform_id.return_value = _user(id=new_object_id())

        with pytest.raises(ValueError, match="already linked to another GAIA user"):
            await PlatformLinkService.link_account(sample_user_id, "discord", "discord123")

    async def test_raises_on_different_platform_id_already_linked(self, mock_repo, sample_user_id):
        mock_repo.get.return_value = _user(
            id=sample_user_id, platform_links={"discord": {"id": "existing_id"}}
        )

        with pytest.raises(ValueError, match="already has a different discord account linked"):
            await PlatformLinkService.link_account(sample_user_id, "discord", "new_id")

    async def test_raises_on_user_not_found(self, mock_repo, sample_user_id):
        mock_repo.get.return_value = None
        mock_repo.link_platform.return_value = None

        with pytest.raises(ValueError, match="User not found"):
            await PlatformLinkService.link_account(sample_user_id, "discord", "discord456")

    async def test_same_platform_id_relink_is_not_new(self, mock_repo, sample_user_id):
        mock_repo.get.return_value = _user(
            id=sample_user_id, platform_links={"discord": {"id": "discord123"}}
        )
        mock_repo.link_platform.return_value = _user(id=sample_user_id)

        result = await PlatformLinkService.link_account(sample_user_id, "discord", "discord123")

        assert result.status == "linked"
        assert result.is_new_link is False

    async def test_stringifies_platform_user_id(self, mock_repo, sample_user_id):
        mock_repo.get.return_value = _user(id=sample_user_id, platform_links={})
        mock_repo.link_platform.return_value = _user(id=sample_user_id)

        result = await PlatformLinkService.link_account(
            sample_user_id, "telegram", unchecked(12345)
        )

        assert result.platform_user_id == "12345"

    async def test_imessage_link_clears_the_pending_registration(
        self, mock_repo, mock_pending_repo, sample_user_id
    ):
        mock_repo.get.return_value = _user(id=sample_user_id, platform_links={})
        mock_repo.link_platform.return_value = _user(id=sample_user_id)
        mock_pending_repo.numbers.append("+15551234567")

        with patch(
            "app.services.platform_link_service.unregister_shared_user", new_callable=AsyncMock
        ) as mock_unregister:
            await PlatformLinkService.link_account(sample_user_id, "imessage", "+15551234567")

        assert mock_pending_repo.numbers == []
        mock_unregister.assert_not_awaited()

    async def test_imessage_link_from_another_number_releases_the_pending_one(
        self, mock_repo, mock_pending_repo, sample_user_id
    ):
        """They registered one number and texted /auth from another — release the stale one."""
        mock_repo.get.return_value = _user(id=sample_user_id, platform_links={})
        mock_repo.link_platform.return_value = _user(id=sample_user_id)
        mock_pending_repo.numbers.append("+15550000000")

        with (
            patch(
                "app.services.platform_link_service.unregister_shared_user",
                new_callable=AsyncMock,
                return_value=True,
            ) as mock_unregister,
            patch("app.services.platform_link_service.log") as mock_log,
        ):
            await PlatformLinkService.link_account(sample_user_id, "imessage", "+15551234567")

        assert mock_pending_repo.numbers == []
        mock_unregister.assert_awaited_once_with("+15550000000")
        mock_log.audit.assert_called_once_with(
            "imessage number unregistered", actor=sample_user_id, provider="imessage"
        )

    async def test_a_registered_number_photon_keeps_after_another_links_stays_tracked(
        self, mock_repo, mock_pending_repo, sample_user_id
    ):
        mock_repo.get.return_value = _user(id=sample_user_id, platform_links={})
        mock_repo.link_platform.return_value = _user(id=sample_user_id)
        mock_pending_repo.numbers.append("+15550000000")

        with patch(
            "app.services.platform_link_service.unregister_shared_user",
            new_callable=AsyncMock,
            side_effect=_photon_down(),
        ):
            await PlatformLinkService.link_account(sample_user_id, "imessage", "+15551234567")

        assert mock_pending_repo.numbers == ["+15550000000"]

    async def test_non_imessage_link_leaves_pending_records_alone(
        self, mock_repo, mock_pending_repo, sample_user_id
    ):
        mock_repo.get.return_value = _user(id=sample_user_id, platform_links={})
        mock_repo.link_platform.return_value = _user(id=sample_user_id)

        await PlatformLinkService.link_account(sample_user_id, "discord", "discord456")

        mock_pending_repo.delete_by_platform_user_id.assert_not_awaited()


class TestLinkSideEffects:
    """The activation step and the day-zero hello a successful link fires."""

    async def test_a_brand_new_link_enqueues_the_hello_for_that_user_and_platform(
        self, mock_repo, sample_user_id, day_zero_pool
    ):
        mock_repo.get.return_value = _user(id=sample_user_id, platform_links={})
        mock_repo.link_platform.return_value = _user(id=sample_user_id)

        await PlatformLinkService.link_account(sample_user_id, "discord", "discord456")

        assert day_zero_pool.jobs == [("send_day_zero_hello", sample_user_id, "discord")]

    async def test_concurrent_new_links_enqueue_one_hello(
        self, mock_repo, sample_user_id, day_zero_pool
    ):
        """Two links landing together still queue the hello once."""
        mock_repo.get.return_value = _user(id=sample_user_id, platform_links={})
        mock_repo.link_platform.return_value = _user(id=sample_user_id)

        await asyncio.gather(
            PlatformLinkService.link_account(sample_user_id, "discord", "discord456"),
            PlatformLinkService.link_account(sample_user_id, "telegram", "tg-1"),
        )

        assert len(day_zero_pool.jobs) == 1

    async def test_two_users_linking_together_are_each_greeted(
        self, mock_repo, sample_user_id, day_zero_pool
    ):
        """The hello is deduplicated per user, never across users."""
        other_user_id = "507f1f77bcf86cd799439099"
        mock_repo.get.side_effect = lambda user_id: _user(id=user_id, platform_links={})
        mock_repo.link_platform.side_effect = lambda user_id, *_a, **_k: _user(id=user_id)

        await asyncio.gather(
            PlatformLinkService.link_account(sample_user_id, "discord", "discord456"),
            PlatformLinkService.link_account(other_user_id, "telegram", "tg-1"),
        )

        assert sorted(day_zero_pool.jobs) == sorted(
            [
                ("send_day_zero_hello", sample_user_id, "discord"),
                ("send_day_zero_hello", other_user_id, "telegram"),
            ]
        )

    async def test_a_same_id_relink_never_re_greets(self, mock_repo, sample_user_id, day_zero_pool):
        mock_repo.get.return_value = _user(
            id=sample_user_id, platform_links={"discord": {"id": "discord123"}}
        )
        mock_repo.link_platform.return_value = _user(id=sample_user_id)

        await PlatformLinkService.link_account(sample_user_id, "discord", "discord123")

        assert day_zero_pool.jobs == []

    async def test_the_hello_carries_the_link_requests_trace_id(
        self, mock_repo, sample_user_id, day_zero_pool
    ):
        mock_repo.get.return_value = _user(id=sample_user_id, platform_links={})
        mock_repo.link_platform.return_value = _user(id=sample_user_id)

        async with log_context("platform_link_test"):
            await PlatformLinkService.link_account(sample_user_id, "discord", "discord456")
            trace_id = get_trace_id()

        assert trace_id
        assert day_zero_pool.job_kwargs[0][TRACE_ID_KWARG] == trace_id

    async def test_a_redis_outage_still_links_and_names_the_cause(self, mock_repo, sample_user_id):
        mock_repo.get.return_value = _user(id=sample_user_id, platform_links={})
        mock_repo.link_platform.return_value = _user(id=sample_user_id)

        with patch(
            "app.services.platform_link_service.RedisPoolManager.get_pool",
            AsyncMock(side_effect=RedisConnectionError("redis is down")),
        ):
            async with log_context("platform_link_test"):
                result = await PlatformLinkService.link_account(sample_user_id, "slack", "slack-1")
                event = dict(log.get())

        assert result.status == "linked"
        assert result.is_new_link is True
        assert event["warnings"] == [
            {
                "msg": "platform_link.day_zero_enqueue_failed",
                "user_id": sample_user_id,
                "platform": "slack",
                "error": "redis is down",
            }
        ]


class TestUnlinkAccount:
    async def test_unlink_ends_the_platform_accounts_bot_sessions(
        self, mock_repo, mock_bot_session_repo, sample_user_id
    ):
        mock_repo.get.return_value = _user(
            id=sample_user_id, platform_links={"telegram": {"id": "tg-42"}}
        )
        mock_repo.unlink_platform.return_value = _user(id=sample_user_id)

        await PlatformLinkService.unlink_account(sample_user_id, "telegram")

        mock_bot_session_repo.delete_for_platform_user.assert_awaited_once_with(
            platform=Platform.TELEGRAM, platform_user_id="tg-42"
        )

    async def test_unlink_with_no_link_on_that_platform_deletes_no_sessions(
        self, mock_repo, mock_bot_session_repo, sample_user_id
    ):
        mock_repo.get.return_value = _user(
            id=sample_user_id, platform_links={"discord": {"id": "d-1"}}
        )
        mock_repo.unlink_platform.return_value = _user(id=sample_user_id)

        await PlatformLinkService.unlink_account(sample_user_id, "telegram")

        mock_bot_session_repo.delete_for_platform_user.assert_not_awaited()

    async def test_a_failed_session_delete_leaves_the_link_for_a_retry(
        self, mock_repo, mock_bot_session_repo, sample_user_id
    ):
        """The link is the only record of which sessions are this user's, so it goes last."""
        mock_repo.get.return_value = _user(
            id=sample_user_id, platform_links={"telegram": {"id": "tg-42"}}
        )
        mock_bot_session_repo.delete_for_platform_user.side_effect = RuntimeError("db down")

        with pytest.raises(RuntimeError):
            await PlatformLinkService.unlink_account(sample_user_id, "telegram")

        mock_repo.unlink_platform.assert_not_awaited()

    async def test_unlinks_successfully(self, mock_repo, sample_user_id):
        mock_repo.unlink_platform.return_value = _user(id=sample_user_id)

        result = await PlatformLinkService.unlink_account(sample_user_id, "discord")

        assert result.status == "disconnected"
        assert result.platform == "discord"
        mock_repo.unlink_platform.assert_awaited_once_with(sample_user_id, "discord")

    async def test_raises_on_user_not_found(self, mock_repo, sample_user_id):
        mock_repo.unlink_platform.return_value = None

        with pytest.raises(ValueError, match="^User not found$"):
            await PlatformLinkService.unlink_account(sample_user_id, "discord")

    async def test_imessage_unlink_releases_photon_registration(self, mock_repo, sample_user_id):
        mock_repo.get.return_value = _user(
            id=sample_user_id, platform_links={"imessage": {"id": "+15551234567"}}
        )
        mock_repo.unlink_platform.return_value = _user(id=sample_user_id)

        with patch(
            "app.services.platform_link_service.unregister_shared_user",
            new_callable=AsyncMock,
            return_value=True,
        ) as mock_unregister:
            result = await PlatformLinkService.unlink_account(sample_user_id, "imessage")

        assert result.status == "disconnected"
        mock_unregister.assert_awaited_once_with("+15551234567")

    async def test_non_imessage_unlink_never_touches_photon(self, mock_repo, sample_user_id):
        mock_repo.get.return_value = _user(
            id=sample_user_id, platform_links={"discord": {"id": "discord123"}}
        )
        mock_repo.unlink_platform.return_value = _user(id=sample_user_id)

        with patch(
            "app.services.platform_link_service.unregister_shared_user", new_callable=AsyncMock
        ) as mock_unregister:
            await PlatformLinkService.unlink_account(sample_user_id, "discord")

        mock_unregister.assert_not_awaited()

    async def test_unlink_without_imessage_link_skips_photon(self, mock_repo, sample_user_id):
        mock_repo.get.return_value = _user(id=sample_user_id)
        mock_repo.unlink_platform.return_value = _user(id=sample_user_id)

        with patch(
            "app.services.platform_link_service.unregister_shared_user", new_callable=AsyncMock
        ) as mock_unregister:
            await PlatformLinkService.unlink_account(sample_user_id, "imessage")

        mock_unregister.assert_not_awaited()

    async def test_photon_failure_still_unlinks_and_warns(self, mock_repo, sample_user_id):
        mock_repo.get.return_value = _user(
            id=sample_user_id, platform_links={"imessage": {"id": "+15551234567"}}
        )
        mock_repo.unlink_platform.return_value = _user(id=sample_user_id)

        with (
            patch(
                "app.services.platform_link_service.unregister_shared_user",
                new_callable=AsyncMock,
                side_effect=create_error(
                    message="Could not disconnect your number from iMessage",
                    why="Photon returned HTTP 500 for DELETE /users/pu-1/",
                    status_code=502,
                ),
            ),
            patch("app.services.platform_link_service.log") as mock_log,
        ):
            result = await PlatformLinkService.unlink_account(sample_user_id, "imessage")

        assert result.status == "disconnected"
        mock_log.warning.assert_called_once()
        assert mock_log.warning.call_args.kwargs["error_type"] == "AppError"

    async def test_a_pending_number_that_differs_is_released_too(
        self, mock_repo, mock_pending_repo, sample_user_id
    ):
        """Deleting a pending record without releasing its number used to strand the seat where even the sweep could not find it."""
        mock_repo.get.return_value = _user(
            id=sample_user_id, platform_links={"imessage": {"id": "+15551234567"}}
        )
        mock_repo.unlink_platform.return_value = _user(id=sample_user_id)
        mock_pending_repo.numbers.append("+15559999999")

        with patch(
            "app.services.platform_link_service.unregister_shared_user",
            new_callable=AsyncMock,
            return_value=True,
        ) as mock_unregister:
            await PlatformLinkService.unlink_account(sample_user_id, "imessage")

        assert sorted(call.args[0] for call in mock_unregister.await_args_list) == [
            "+15551234567",
            "+15559999999",
        ]
        assert mock_pending_repo.numbers == []

    async def test_a_number_photon_would_not_release_stays_tracked_for_the_sweep(
        self, mock_repo, mock_pending_repo, sample_user_id
    ):
        """The sweep only scans pending records — deleting one after a failed release orphans the number on Photon forever."""
        mock_repo.get.return_value = _user(
            id=sample_user_id, platform_links={"imessage": {"id": "+15551234567"}}
        )
        mock_repo.unlink_platform.return_value = _user(id=sample_user_id)

        with (
            patch(
                "app.services.platform_link_service.unregister_shared_user",
                new_callable=AsyncMock,
                side_effect=_photon_down(),
            ),
            patch("app.services.platform_link_service.log") as mock_log,
        ):
            result = await PlatformLinkService.unlink_account(sample_user_id, "imessage")

        assert result.status == "disconnected"
        assert mock_pending_repo.numbers == ["+15551234567"]
        recorded = mock_pending_repo.record.await_args.kwargs
        assert recorded["user_id"] == sample_user_id
        assert recorded["platform"] == "imessage"
        assert recorded["platform_user_id"] == "+15551234567"
        # Timezone-aware, or the sweep's TTL comparison silently drifts by the
        # host's offset.
        assert recorded["created_at"].tzinfo is UTC
        mock_log.warning.assert_called_once()

    async def test_a_pending_record_for_the_linked_number_is_released_once(
        self, mock_repo, mock_pending_repo, sample_user_id
    ):
        """The linked number is usually also the pending one; releasing it twice would hand Photon a delete for a seat it no longer holds."""
        mock_repo.get.return_value = _user(
            id=sample_user_id, platform_links={"imessage": {"id": "+15551234567"}}
        )
        mock_repo.unlink_platform.return_value = _user(id=sample_user_id)
        mock_pending_repo.numbers.append("+15551234567")

        with patch(
            "app.services.platform_link_service.unregister_shared_user",
            new_callable=AsyncMock,
            return_value=True,
        ) as mock_unregister:
            await PlatformLinkService.unlink_account(sample_user_id, "imessage")

        assert mock_unregister.await_count == 1
        assert last_await(mock_unregister).args[0] == "+15551234567"

    async def test_every_number_photon_would_not_release_stays_tracked(
        self, mock_repo, mock_pending_repo, sample_user_id
    ):
        mock_repo.get.return_value = _user(
            id=sample_user_id, platform_links={"imessage": {"id": "+15551234567"}}
        )
        mock_repo.unlink_platform.return_value = _user(id=sample_user_id)
        mock_pending_repo.numbers.append("+15559999999")

        with patch(
            "app.services.platform_link_service.unregister_shared_user",
            new_callable=AsyncMock,
            side_effect=_photon_down(),
        ):
            await PlatformLinkService.unlink_account(sample_user_id, "imessage")

        assert mock_pending_repo.numbers == ["+15559999999", "+15551234567"]

    async def test_a_number_another_account_is_connecting_keeps_its_seat(
        self, mock_repo, mock_pending_repo, sample_user_id
    ):
        mock_repo.get.return_value = _user(
            id=sample_user_id, platform_links={"imessage": {"id": "+15551234567"}}
        )
        mock_repo.unlink_platform.return_value = _user(id=sample_user_id)
        mock_pending_repo.record.side_effect = None
        mock_pending_repo.record.return_value = None

        with patch(
            "app.services.platform_link_service.unregister_shared_user", new_callable=AsyncMock
        ) as mock_unregister:
            await PlatformLinkService.unlink_account(sample_user_id, "imessage")

        mock_unregister.assert_not_awaited()

    async def test_a_user_with_neither_a_link_nor_a_pending_record_calls_photon_never(
        self, mock_repo, mock_pending_repo, sample_user_id
    ):
        mock_repo.get.return_value = _user(id=sample_user_id)
        mock_repo.unlink_platform.return_value = _user(id=sample_user_id)

        with patch(
            "app.services.platform_link_service.unregister_shared_user", new_callable=AsyncMock
        ) as mock_unregister:
            await PlatformLinkService.unlink_account(sample_user_id, "imessage")

        mock_unregister.assert_not_awaited()
        assert mock_pending_repo.numbers == []

    async def test_a_non_imessage_unlink_still_clears_its_pending_record(
        self, mock_repo, mock_pending_repo, sample_user_id
    ):
        # The early return for other platforms must not skip the cleanup.
        mock_repo.get.return_value = _user(
            id=sample_user_id, platform_links={"discord": {"id": "d1"}}
        )
        mock_repo.unlink_platform.return_value = _user(id=sample_user_id)

        await PlatformLinkService.unlink_account(sample_user_id, "discord")

        mock_pending_repo.delete_for_user.assert_awaited_once_with(sample_user_id, "discord")
        mock_pending_repo.record.assert_not_awaited()

    async def test_each_release_is_attributed_to_the_user_unlinking(
        self, mock_repo, mock_pending_repo, sample_user_id
    ):
        """The release helper is handed the user id, not just the number — the audit line and failure warning key on it."""
        mock_repo.get.return_value = _user(
            id=sample_user_id, platform_links={"imessage": {"id": "+15551234567"}}
        )
        mock_repo.unlink_platform.return_value = _user(id=sample_user_id)
        mock_pending_repo.numbers.append("+15559999999")

        with patch(
            "app.services.platform_link_service._release_imessage_number",
            new_callable=AsyncMock,
            return_value=True,
        ) as mock_release:
            await PlatformLinkService.unlink_account(sample_user_id, "imessage")

        assert sorted(call.args for call in mock_release.await_args_list) == [
            (sample_user_id, "+15551234567"),
            (sample_user_id, "+15559999999"),
        ]


@pytest.mark.usefixtures("mock_repo")
class TestRegisterPendingImessageNumber:
    async def test_records_the_pending_registration(self, mock_pending_repo, sample_user_id):
        with patch(
            "app.services.platform_link_service.unregister_shared_user", new_callable=AsyncMock
        ) as mock_unregister:
            await register_pending_imessage_number(sample_user_id, "+15551234567")

        recorded = mock_pending_repo.record.await_args.kwargs
        assert recorded["user_id"] == sample_user_id
        assert recorded["platform"] == "imessage"
        assert recorded["platform_user_id"] == "+15551234567"
        # The expiry clock the sweep measures against — a naive stamp would
        # compare against a tz-aware cutoff and blow up mid-sweep.
        assert recorded["created_at"].tzinfo is UTC
        mock_unregister.assert_not_awaited()

    async def test_swapping_numbers_releases_the_previous_one(
        self, mock_pending_repo, sample_user_id
    ):
        mock_pending_repo.numbers.append("+15550000000")

        with (
            patch(
                "app.services.platform_link_service.unregister_shared_user",
                new_callable=AsyncMock,
                return_value=True,
            ) as mock_unregister,
            patch("app.services.platform_link_service.log") as mock_log,
        ):
            await register_pending_imessage_number(sample_user_id, "+15551234567")

        mock_unregister.assert_awaited_once_with("+15550000000")
        mock_log.audit.assert_called_once_with(
            "imessage number unregistered", actor=sample_user_id, provider="imessage"
        )
        assert mock_pending_repo.numbers == ["+15551234567"]

    @pytest.mark.regression
    async def test_swapping_never_releases_a_number_another_account_has_linked(
        self, mock_repo, mock_pending_repo, sample_user_id
    ):
        mock_pending_repo.numbers.append("+15550000000")
        _link_to_another_account(mock_repo, "+15550000000")

        with patch(
            "app.services.platform_link_service.unregister_shared_user", new_callable=AsyncMock
        ) as mock_unregister:
            await register_pending_imessage_number(sample_user_id, "+15551234567")

        mock_unregister.assert_not_awaited()
        assert mock_pending_repo.numbers == ["+15551234567"]

    async def test_re_registering_the_same_number_keeps_it(self, mock_pending_repo, sample_user_id):
        mock_pending_repo.numbers.append("+15551234567")

        with patch(
            "app.services.platform_link_service.unregister_shared_user", new_callable=AsyncMock
        ) as mock_unregister:
            await register_pending_imessage_number(sample_user_id, "+15551234567")

        mock_unregister.assert_not_awaited()
        mock_pending_repo.record.assert_awaited_once()

    async def test_a_failed_release_keeps_both_numbers_recorded(
        self, mock_pending_repo, sample_user_id
    ):
        mock_pending_repo.numbers.append("+15550000000")

        with (
            patch(
                "app.services.platform_link_service.unregister_shared_user",
                new_callable=AsyncMock,
                side_effect=_photon_down(),
            ),
            patch("app.services.platform_link_service.log") as mock_log,
        ):
            await register_pending_imessage_number(sample_user_id, "+15551234567")

        assert mock_log.warning.call_args.kwargs["user"] == {"id": sample_user_id}
        assert mock_log.warning.call_args.args == ("imessage photon unregister failed",)
        assert mock_log.warning.call_args.kwargs["error_type"] == "AppError"
        assert (
            mock_log.warning.call_args.kwargs["error"]
            == "Could not disconnect your number from iMessage"
        )
        assert mock_pending_repo.numbers == ["+15550000000", "+15551234567"]

    async def test_number_pending_on_another_account_is_a_conflict(
        self, mock_pending_repo, sample_user_id
    ):
        mock_pending_repo.record.side_effect = None
        mock_pending_repo.record.return_value = None
        mock_pending_repo.numbers.append("+15550000000")

        with pytest.raises(AppError) as exc_info:
            await register_pending_imessage_number(sample_user_id, "+15551234567")

        error = exc_info.value
        assert error.status_code == 409
        assert error.message == "That number is already being connected on another account"
        assert error.why == (
            "a pending imessage registration for this number belongs to a different GAIA user"
        )
        assert error.fix == (
            "finish or disconnect the other account's iMessage setup, or use a different number"
        )
        # The number they had is still theirs: nothing replaced it.
        assert mock_pending_repo.numbers == ["+15550000000"]


class TestReapAbandonedImessageRegistrations:
    async def test_releases_and_deletes_expired_records(
        self, mock_repo, mock_pending_repo, sample_user_id
    ):
        expired = datetime(2026, 8, 14, tzinfo=UTC)
        mock_pending_repo.find_older_than.return_value = [
            _pending(sample_user_id, "+15550000001", created_at=expired),
            _pending(sample_user_id, "+15550000002", created_at=expired),
        ]

        with (
            patch(
                "app.services.platform_link_service.unregister_shared_user",
                new_callable=AsyncMock,
                return_value=True,
            ) as mock_unregister,
            patch("app.services.platform_link_service.log") as mock_log,
        ):
            reaped = await reap_abandoned_imessage_registrations(NOW)

        assert reaped == 2
        assert (
            mock_log.audit.call_args_list
            == [
                call("imessage number unregistered", actor=sample_user_id, provider="imessage"),
                call(
                    "imessage abandoned registration reaped",
                    actor=sample_user_id,
                    provider="imessage",
                ),
            ]
            * 2
        )
        assert mock_pending_repo.find_older_than.await_args.args == (
            "imessage",
            NOW - IMESSAGE_PENDING_REGISTRATION_TTL,
        )
        assert [call.args[0] for call in mock_unregister.await_args_list] == [
            "+15550000001",
            "+15550000002",
        ]
        assert [
            call.args for call in mock_pending_repo.delete_by_platform_user_id.await_args_list
        ] == [("imessage", "+15550000001"), ("imessage", "+15550000002")]

    async def test_keeps_the_record_when_photon_release_fails(
        self, mock_repo, mock_pending_repo, sample_user_id
    ):
        """A record deleted after a failed release would strand the pool seat forever."""
        mock_pending_repo.find_older_than.return_value = [
            _pending(sample_user_id, "+15550000001"),
            _pending(sample_user_id, "+15550000002"),
        ]

        with (
            patch(
                "app.services.platform_link_service.unregister_shared_user",
                new_callable=AsyncMock,
                side_effect=[_photon_down(), True],
            ),
            patch("app.services.platform_link_service.log") as mock_log,
        ):
            reaped = await reap_abandoned_imessage_registrations(NOW)

        assert reaped == 1
        mock_log.warning.assert_called_once()
        assert [
            call.args for call in mock_pending_repo.delete_by_platform_user_id.await_args_list
        ] == [("imessage", "+15550000002")]

    @pytest.mark.regression
    async def test_a_number_any_account_has_linked_is_never_released(
        self, mock_repo, mock_pending_repo, sample_user_id
    ):
        """With two pending records, the sweep must skip the one now linked and keep going, not stop at the first skip."""
        mock_pending_repo.find_older_than.return_value = [
            _pending(sample_user_id, "+15551234567"),
            _pending(sample_user_id, "+15550000001"),
        ]
        _link_to_another_account(mock_repo, "+15551234567")

        with patch(
            "app.services.platform_link_service.unregister_shared_user",
            new_callable=AsyncMock,
            return_value=True,
        ) as mock_unregister:
            reaped = await reap_abandoned_imessage_registrations(NOW)

        assert reaped == 1
        mock_unregister.assert_awaited_once_with("+15550000001")
        # The linked number's record is still retired — it is stale bookkeeping.
        assert [c.args for c in mock_pending_repo.delete_by_platform_user_id.await_args_list] == [
            ("imessage", "+15551234567"),
            ("imessage", "+15550000001"),
        ]

    async def test_reaps_nothing_when_no_record_is_expired(self, mock_repo, mock_pending_repo):
        with patch(
            "app.services.platform_link_service.unregister_shared_user", new_callable=AsyncMock
        ) as mock_unregister:
            reaped = await reap_abandoned_imessage_registrations(NOW)

        assert reaped == 0
        mock_unregister.assert_not_awaited()
        mock_pending_repo.delete_by_platform_user_id.assert_not_awaited()


class TestGetLinkedPlatforms:
    async def test_returns_linked_platforms(self, mock_repo, sample_user_id):
        mock_repo.get.return_value = _user(
            id=sample_user_id,
            platform_links={
                "discord": {
                    "id": "discord123",
                    "username": "TestUser#1234",
                    "display_name": "Test User",
                }
            },
            platform_links_connected_at={"discord": datetime(2024, 1, 1, tzinfo=UTC)},
        )

        result = await PlatformLinkService.get_linked_platforms(sample_user_id)

        # Whole entry, keys included: the frontend reads these exact names.
        assert result == {
            "discord": {
                "platform": "discord",
                "platformUserId": "discord123",
                "username": "TestUser#1234",
                "displayName": "Test User",
                "connectedAt": "2024-01-01T00:00:00+00:00",
            }
        }

    async def test_returns_empty_when_user_not_found(self, mock_repo):
        mock_repo.get.return_value = None
        assert await PlatformLinkService.get_linked_platforms(new_object_id()) == {}

    async def test_skips_an_empty_id(self, mock_repo, sample_user_id):
        mock_repo.get.return_value = _user(
            id=sample_user_id,
            platform_links={"slack": {"id": "slack123"}, "whatsapp": {"id": ""}},
        )

        result = await PlatformLinkService.get_linked_platforms(sample_user_id)

        assert set(result) == {"slack"}

    async def test_no_platform_links_returns_empty(self, mock_repo, sample_user_id):
        mock_repo.get.return_value = _user(id=sample_user_id)
        assert await PlatformLinkService.get_linked_platforms(sample_user_id) == {}


PLAN_PATCH = "app.services.platform_link_service.payment_service.get_cached_plan_type"


class TestStartPlatformConnect:
    async def test_unsupported_platform_error_names_the_valid_platforms(self):
        with pytest.raises(AppError) as exc_info:
            await start_platform_connect("user-1", "twitch")

        error = exc_info.value
        assert error.status_code == 400
        assert error.message == "Unsupported platform 'twitch'"
        assert error.fix == "Use one of: discord, slack, telegram, whatsapp, imessage"

    async def test_discord_oauth_builds_state_and_url(self):
        with (
            patch("app.services.platform_link_service.settings") as mock_settings,
            patch(
                "app.services.platform_link_service.create_oauth_state",
                new_callable=AsyncMock,
                return_value="state123",
            ) as mock_state,
        ):
            mock_settings.DISCORD_OAUTH_CLIENT_ID = "client_123"
            mock_settings.DISCORD_OAUTH_REDIRECT_URI = "http://localhost/callback"

            result = await start_platform_connect("user-1", "discord")

        # Every kwarg: a state filed under the wrong user or integration is a
        # callback that can never be redeemed.
        mock_state.assert_awaited_once_with(
            user_id="user-1",
            redirect_path="/settings?section=linked-accounts",
            integration_id="discord",
            start=None,
        )
        assert result == InitiatePlatformConnectResponse(
            auth_url=(
                "https://discord.com/api/oauth2/authorize"
                "?client_id=client_123"
                "&redirect_uri=http%3A//localhost/callback"
                "&response_type=code&scope=identify&state=state123"
            ),
            auth_type="oauth",
        )
        # OAuth responses explicitly carry no instructions and no action link —
        # the manual-flow fields must be present-and-None, never defaulted away.
        assert result.model_fields_set == {"auth_url", "auth_type", "instructions", "action_link"}

    @pytest.mark.parametrize("platform", ["discord", "slack"])
    async def test_through_a_link_answers_with_gaias_page_and_starts_nothing_yet(self, platform):
        link = "https://heygaia.io/connect/abc"
        module = "app.services.platform_link_service"
        with (
            patch.object(settings, "DISCORD_OAUTH_CLIENT_ID", "d"),
            patch.object(settings, "SLACK_OAUTH_CLIENT_ID", "s"),
            patch(f"{module}.create_oauth_state", new_callable=AsyncMock) as state,
            patch(f"{module}.build_connect_link_url", AsyncMock(return_value=link)) as build,
        ):
            result = await start_platform_connect(
                "user-1", platform, start=ConnectStart(through_link=True)
            )

        assert result == InitiatePlatformConnectResponse(auth_url=link, auth_type="oauth")
        build.assert_awaited_once_with("user-1", platform, chat_app=True)
        state.assert_not_awaited()

    async def test_a_link_that_cannot_be_stored_is_an_error_not_a_dead_link(self):
        module = "app.services.platform_link_service"
        with (
            patch.object(settings, "SLACK_OAUTH_CLIENT_ID", "s"),
            patch(f"{module}.build_connect_link_url", AsyncMock(return_value=None)),
            pytest.raises(AppError) as exc_info,
        ):
            await start_platform_connect("user-1", "slack", start=ConnectStart(through_link=True))

        assert exc_info.value.status_code == 503
        assert exc_info.value.message == "Couldn't start linking Slack. Please try again."

    async def test_telegram_has_no_sign_in_to_put_behind_a_link(self):
        with patch("app.services.platform_link_service.settings") as mock_settings:
            mock_settings.telegram_bot_username = "gaia_bot"
            result = await start_platform_connect(
                "user-1", "telegram", start=ConnectStart(through_link=True)
            )

        assert result.action_link == "https://t.me/gaia_bot"

    async def test_slack_oauth_builds_state_and_url(self):
        with (
            patch("app.services.platform_link_service.settings") as mock_settings,
            patch(
                "app.services.platform_link_service.create_oauth_state",
                new_callable=AsyncMock,
                return_value="slack_state",
            ) as mock_state,
        ):
            mock_settings.DISCORD_OAUTH_CLIENT_ID = None
            mock_settings.SLACK_OAUTH_CLIENT_ID = "client_slack"
            mock_settings.SLACK_OAUTH_REDIRECT_URI = "http://localhost/slack/cb"

            result = await start_platform_connect("user-1", "slack")

        mock_state.assert_awaited_once_with(
            user_id="user-1",
            redirect_path="/settings?section=linked-accounts",
            integration_id="slack",
            start=None,
        )
        assert result == InitiatePlatformConnectResponse(
            auth_url=(
                "https://slack.com/oauth/v2/authorize"
                "?client_id=client_slack"
                "&redirect_uri=http%3A//localhost/slack/cb"
                "&user_scope=identity.basic&state=slack_state"
            ),
            auth_type="oauth",
        )
        assert result.model_fields_set == {"auth_url", "auth_type", "instructions", "action_link"}

    async def test_unconfigured_discord_is_501_even_when_slack_oauth_exists(self):
        """An unconfigured platform must raise, not fall into the other platform's OAuth branch."""
        with patch("app.services.platform_link_service.settings") as mock_settings:
            mock_settings.DISCORD_OAUTH_CLIENT_ID = None
            mock_settings.SLACK_OAUTH_CLIENT_ID = "client_slack"

            with pytest.raises(AppError) as exc_info:
                await start_platform_connect("user-1", "discord")

        error = exc_info.value
        assert error.status_code == 501
        assert error.message == "discord connect is not configured"
        assert error.fix == (
            "Connect this platform from the GAIA settings page once OAuth is set up"
        )

    async def test_unconfigured_slack_is_501_even_when_discord_oauth_exists(self):
        with patch("app.services.platform_link_service.settings") as mock_settings:
            mock_settings.DISCORD_OAUTH_CLIENT_ID = "client_123"
            mock_settings.SLACK_OAUTH_CLIENT_ID = None

            with pytest.raises(AppError) as exc_info:
                await start_platform_connect("user-1", "slack")

        error = exc_info.value
        assert error.status_code == 501
        assert error.message == "slack connect is not configured"

    async def test_telegram_manual_flow_names_the_instances_bot(self):
        with patch("app.services.platform_link_service.settings") as mock_settings:
            mock_settings.telegram_bot_username = "my_gaia_bot"

            result = await start_platform_connect("user-1", "telegram")

        assert result.auth_url is None
        assert result.instructions == ("Send /auth to @my_gaia_bot on Telegram.")
        assert result.action_link == "https://t.me/my_gaia_bot"
        # auth_url is explicitly None for a manual flow, not just defaulted.
        assert result.model_fields_set == {"auth_url", "auth_type", "instructions", "action_link"}

    async def test_telegram_without_a_bot_is_501_not_someone_elses_bot(self):
        with patch("app.services.platform_link_service.settings") as mock_settings:
            mock_settings.telegram_bot_username = None

            with pytest.raises(AppError) as exc_info:
                await start_platform_connect("user-1", "telegram")

        assert exc_info.value.status_code == 501
        assert exc_info.value.message == "telegram connect is not configured"
        assert exc_info.value.fix == (
            "The instance administrator adds a Telegram bot with 'gaia bots add telegram'."
        )

    async def test_whatsapp_manual_flow_builds_the_wa_me_link(self):
        with patch("app.services.platform_link_service.settings") as mock_settings:
            mock_settings.WHATSAPP_PHONE_NUMBER = "15551234567"

            result = await start_platform_connect("user-1", "whatsapp")

        assert result.auth_url is None
        assert result.instructions == ("Send /auth to +15551234567 on WhatsApp.")
        assert result.action_link == "https://wa.me/15551234567"
        assert result.model_fields_set == {"auth_url", "auth_type", "instructions", "action_link"}

    async def test_whatsapp_without_a_number_still_says_how_to_link(self):
        with patch("app.services.platform_link_service.settings") as mock_settings:
            mock_settings.WHATSAPP_PHONE_NUMBER = None

            result = await start_platform_connect("user-1", "whatsapp")

        assert result.instructions == ("Send /auth to the GAIA number on WhatsApp.")
        assert result.action_link is None

    async def test_imessage_without_phone_is_a_422_carrying_photon_context(self):
        """The why/fix fields are the caller's only explanation that a phone is mandatory — they must arrive intact."""
        with (
            patch(PLAN_PATCH, new_callable=AsyncMock, return_value=PlanType.PRO),
            pytest.raises(AppError) as exc_info,
        ):
            await start_platform_connect("user-1", "imessage", phone=None)

        error = exc_info.value
        assert error.status_code == 422
        assert error.message == (
            "A phone number in E.164 format (e.g. +15551234567) is required for iMessage."
        )
        assert error.why == "Photon's shared pool delivers only to allowlisted numbers"
        assert error.fix == "Pass a phone number in E.164 format (e.g. +15551234567)"

    @pytest.mark.regression
    @pytest.mark.parametrize(
        ("other_owns_it", "own_links", "code"),
        [
            (True, {}, "platform_account_taken"),
            (False, {"imessage": {"id": "+15559999999"}}, "account_has_other_platform_account"),
        ],
        ids=["linked-to-another-account", "a-different-number-linked-here"],
    )
    async def test_imessage_refuses_a_number_it_could_not_link(
        self, mock_repo, sample_user_id, other_owns_it, own_links, code
    ):
        """Refused before Photon hears of the number, so nobody's seat is touched."""
        mock_repo.get.return_value = _user(id=sample_user_id, platform_links=own_links)
        if other_owns_it:
            _link_to_another_account(mock_repo, "+15551234567")

        with (
            patch(PLAN_PATCH, new_callable=AsyncMock, return_value=PlanType.PRO),
            patch("app.services.platform_link_service.enforce_rate_limit", new_callable=AsyncMock),
            patch(
                "app.services.platform_link_service.register_shared_user", new_callable=AsyncMock
            ) as register,
            pytest.raises(AppError) as exc_info,
        ):
            await start_platform_connect(sample_user_id, "imessage", phone="+15551234567")

        assert (exc_info.value.status_code, exc_info.value.code) == (409, code)
        register.assert_not_awaited()

    async def test_imessage_registers_again_the_number_this_account_already_linked(
        self, mock_repo, sample_user_id
    ):
        phone = "+15551234567"
        owner = _user(id=sample_user_id, platform_links={"imessage": {"id": phone}})
        mock_repo.get.return_value = owner
        mock_repo.get_by_platform_id = AsyncMock(return_value=owner)
        seat = PhotonUser(id="pu_123", phoneNumber=phone, assignedPhoneNumber="+14155955082")

        with (
            patch(PLAN_PATCH, new_callable=AsyncMock, return_value=PlanType.PRO),
            patch("app.services.platform_link_service.enforce_rate_limit", new_callable=AsyncMock),
            patch(
                "app.services.platform_link_service.register_shared_user",
                new_callable=AsyncMock,
                return_value=seat,
            ) as register,
            patch(
                "app.services.platform_link_service.register_pending_imessage_number",
                new_callable=AsyncMock,
            ),
        ):
            result = await start_platform_connect(sample_user_id, "imessage", phone=phone)

        assert result.contact_number == "+14155955082"
        register.assert_awaited_once_with(phone)


class TestDisconnectPlatformAccount:
    async def test_success_clears_bot_cache_and_audits(
        self, sample_user_id: str, posthog_events: list[dict[str, object]]
    ) -> None:
        link_entry = {"platformUserId": "DISC999"}
        unlink_result = DisconnectPlatformResponse(status="disconnected", platform=Platform.DISCORD)
        with (
            patch(
                "app.services.platform_link_service.PlatformLinkService.get_linked_platforms",
                new_callable=AsyncMock,
                return_value={"discord": link_entry},
            ) as mock_get,
            patch(
                "app.services.platform_link_service.PlatformLinkService.unlink_account",
                new_callable=AsyncMock,
                return_value=unlink_result,
            ) as mock_unlink,
            patch("app.services.platform_link_service.redis_cache") as mock_cache,
            patch("app.services.platform_link_service.log") as mock_log,
        ):
            mock_cache.client = AsyncMock()
            result = await disconnect_platform_account(sample_user_id, "discord")

        assert result is unlink_result
        # The id is what scopes the lookup — a None here would silently match nothing.
        mock_get.assert_awaited_once_with(sample_user_id)
        mock_unlink.assert_awaited_once_with(sample_user_id, "discord")
        mock_cache.client.delete.assert_awaited_once_with("bot_user:discord:DISC999")
        mock_log.audit.assert_called_once_with(
            "platform account unlinked",
            actor=sample_user_id,
            resource=hash_platform_user_id("DISC999"),
            provider="discord",
        )
        # The agent tool reaches this from an ARQ executor run with no request
        # context, so the owner must be named explicitly.
        [event] = posthog_events
        assert event["event"] == IntegrationDisconnected.event
        assert event["distinct_id"] == sample_user_id
        properties = event["properties"]
        assert isinstance(properties, dict)
        assert at(properties, "integration_id") == "discord"

    async def test_never_linked_platform_is_a_404_not_a_silent_noop(self, sample_user_id):
        with (
            patch(
                "app.services.platform_link_service.PlatformLinkService.get_linked_platforms",
                new_callable=AsyncMock,
                return_value={},
            ),
            patch(
                "app.services.platform_link_service.PlatformLinkService.unlink_account",
                new_callable=AsyncMock,
            ) as mock_unlink,
            pytest.raises(AppError) as exc_info,
        ):
            await disconnect_platform_account(sample_user_id, "discord")

        error = exc_info.value
        assert error.status_code == 404
        assert error.message == "No discord account is linked"
        assert error.fix == "Check account/linked-accounts for what is actually connected"
        mock_unlink.assert_not_awaited()

    async def test_unlink_rejection_is_audited_and_reraised_as_404(self, sample_user_id):
        with (
            patch(
                "app.services.platform_link_service.PlatformLinkService.get_linked_platforms",
                new_callable=AsyncMock,
                return_value={"discord": {"platformUserId": "DISC999"}},
            ),
            patch(
                "app.services.platform_link_service.PlatformLinkService.unlink_account",
                new_callable=AsyncMock,
                side_effect=ValueError("boom"),
            ) as mock_unlink,
            patch("app.services.platform_link_service.log") as mock_log,
            pytest.raises(AppError) as exc_info,
        ):
            await disconnect_platform_account(sample_user_id, "discord")

        error = exc_info.value
        assert error.status_code == 404
        assert error.message == "boom"
        mock_unlink.assert_awaited_once_with(sample_user_id, "discord")
        # Whole audit line, every field: this is the trace an operator reconciles
        # a rejected unlink against.
        mock_log.audit.assert_called_once_with(
            "platform account unlink rejected",
            actor=sample_user_id,
            provider="discord",
            reason="unlink_failed",
            error_type="ValueError",
        )


class TestOpenPlatformChat:
    async def test_returns_the_session_conversation_and_captures(
        self, sample_user_id: str, posthog_events: list[dict[str, object]]
    ) -> None:
        user = AuthenticatedUser(user_id=sample_user_id, email="test@example.com")
        with (
            patch(
                "app.services.platform_link_service.PlatformLinkService.get_linked_platforms",
                new_callable=AsyncMock,
                return_value={"telegram": {"platformUserId": "12345"}},
            ) as mock_linked,
            patch(
                "app.services.platform_link_service.BotService.get_or_create_session",
                new_callable=AsyncMock,
                return_value="conv-telegram",
            ) as mock_session,
        ):
            result = await open_platform_chat(sample_user_id, "telegram", user)

        assert result == "conv-telegram"
        mock_linked.assert_awaited_once_with(sample_user_id)
        mock_session.assert_awaited_once_with("telegram", "12345", None, user, is_dm=True)
        [event] = posthog_events
        assert event["event"] == "bot:chat_opened"
        assert event["distinct_id"] == sample_user_id
        properties = event["properties"]
        assert isinstance(properties, dict)
        assert at(properties, "platform") == "telegram"

    async def test_unlinked_platform_is_a_404(self, sample_user_id: str) -> None:
        user = AuthenticatedUser(user_id=sample_user_id, email="test@example.com")
        with (
            patch(
                "app.services.platform_link_service.PlatformLinkService.get_linked_platforms",
                new_callable=AsyncMock,
                return_value={},
            ),
            patch(
                "app.services.platform_link_service.BotService.get_or_create_session",
                new_callable=AsyncMock,
            ) as mock_session,
            pytest.raises(AppError) as exc_info,
        ):
            await open_platform_chat(sample_user_id, "telegram", user)

        assert exc_info.value.status_code == 404
        assert exc_info.value.message == "No telegram account is linked"
        assert exc_info.value.fix == "Check account/linked-accounts for what is actually connected"
        mock_session.assert_not_awaited()
