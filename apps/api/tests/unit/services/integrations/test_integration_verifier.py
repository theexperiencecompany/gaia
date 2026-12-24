"""Unit tests for the provider-confirmed integration verifier."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from tests.helpers import last_await

from app.constants.integrations import IntegrationStatus
from app.models.integration_models import IntegrationAccount, UserIntegrationDocument
from app.services.integrations.integration_verifier import (
    reconcile_stale_integrations,
    verify_user_integration,
)

pytestmark = pytest.mark.unit

MODULE = "app.services.integrations.integration_verifier"
USER_ID = "user123"


def _doc(
    integration_id: str,
    status: IntegrationStatus,
    *,
    connected_at: datetime | None = None,
    last_verified_at: datetime | None = None,
    accounts: list[IntegrationAccount] | None = None,
    primary_account_id: str | None = "ca_1",
) -> UserIntegrationDocument:
    if accounts is None:
        accounts = [
            IntegrationAccount(id="ca_1", connected_account_id="ca_1", label="ada@example.com")
        ]
    return UserIntegrationDocument(
        user_id=USER_ID,
        integration_id=integration_id,
        status=status,
        connected_at=connected_at,
        last_verified_at=last_verified_at,
        accounts=accounts,
        primary_account_id=primary_account_id,
    )


@pytest.fixture
def mock_repo():
    with (
        patch(f"{MODULE}.user_integration_repository") as repo,
        patch(f"{MODULE}.invalidate_user_integration_caches", new_callable=AsyncMock) as invalidate,
        patch(f"{MODULE}.publish_connected", new_callable=AsyncMock) as publish,
        patch(f"{MODULE}.announce_integration_changed", new_callable=AsyncMock) as announce,
    ):
        repo.record_verification = AsyncMock(return_value=True)
        repo.invalidate_caches = invalidate
        repo.publish_connected = publish
        repo.announce_changed = announce
        yield repo


def _composio(integration_id: str, provider: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=integration_id, managed_by="composio", provider=provider, mcp_config=None
    )


def _auth_mcp(integration_id: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=integration_id,
        managed_by="mcp",
        provider=integration_id,
        mcp_config=SimpleNamespace(requires_auth=True),
    )


class TestVerifyComposio:
    async def test_a_created_row_the_provider_confirms_becomes_connected(self, mock_repo):
        mock_repo.get_for_user = AsyncMock(return_value=_doc("gmail", IntegrationStatus.CREATED))
        service = MagicMock()
        service.list_active_account_ids = AsyncMock(return_value={"gmail": {"ca_1"}})

        with (
            patch(
                f"{MODULE}.get_integration_by_id", return_value=_composio("gmail", "gmail")
            ) as get_integration,
            patch(f"{MODULE}.get_composio_service", return_value=service),
        ):
            result = await verify_user_integration(USER_ID, "gmail")

        assert result is IntegrationStatus.CONNECTED
        mock_repo.get_for_user.assert_awaited_once_with(USER_ID, "gmail")
        get_integration.assert_called_once_with("gmail")
        service.list_active_account_ids.assert_awaited_once_with(["gmail"], USER_ID)
        mock_repo.record_verification.assert_awaited_once_with(
            USER_ID,
            "gmail",
            status=IntegrationStatus.CONNECTED,
            expected_status=IntegrationStatus.CREATED,
            expected_last_verified_at=None,
        )
        mock_repo.invalidate_caches.assert_awaited_once_with(USER_ID)
        published = last_await(mock_repo.publish_connected).args[0]
        assert (published.user_id, published.integration_id) == (USER_ID, "gmail")
        assert published.newly_connected is True
        assert published.reconnected is False
        # A recovered integration is live as a whole, so the work its death paused resumes.
        assert published.primary_live is True
        mock_repo.announce_changed.assert_not_awaited()

    async def test_a_created_row_the_provider_denies_stays_created(self, mock_repo):
        mock_repo.get_for_user = AsyncMock(return_value=_doc("gmail", IntegrationStatus.CREATED))
        service = MagicMock()
        service.list_active_account_ids = AsyncMock(return_value={"gmail": set()})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=_composio("gmail", "gmail")),
            patch(f"{MODULE}.get_composio_service", return_value=service),
        ):
            result = await verify_user_integration(USER_ID, "gmail")

        assert result is IntegrationStatus.CREATED
        # Same status but never verified: the confirmation still lands.
        mock_repo.record_verification.assert_awaited_once_with(
            USER_ID,
            "gmail",
            status=IntegrationStatus.CREATED,
            expected_status=IntegrationStatus.CREATED,
            expected_last_verified_at=None,
        )

    async def test_a_live_grant_with_no_account_does_not_promote(self, mock_repo):
        """A lost OAuth callback leaves a live grant GAIA cannot resolve an account for; CONNECTED would break pinned-account tools."""
        mock_repo.get_for_user = AsyncMock(
            return_value=_doc(
                "gmail", IntegrationStatus.CREATED, accounts=[], primary_account_id=None
            )
        )
        service = MagicMock()
        service.list_active_account_ids = AsyncMock(return_value={"gmail": {"ca_1"}})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=_composio("gmail", "gmail")),
            patch(f"{MODULE}.get_composio_service", return_value=service),
        ):
            result = await verify_user_integration(USER_ID, "gmail")

        assert result is IntegrationStatus.CREATED
        mock_repo.record_verification.assert_awaited_once_with(
            USER_ID,
            "gmail",
            status=IntegrationStatus.CREATED,
            expected_status=IntegrationStatus.CREATED,
            expected_last_verified_at=None,
        )

    async def test_a_live_grant_without_a_primary_account_does_not_promote(self, mock_repo):
        """Accounts recorded but none primary: still nothing a pinned-account tool can resolve."""
        mock_repo.get_for_user = AsyncMock(
            return_value=_doc("gmail", IntegrationStatus.CREATED, primary_account_id=None)
        )
        service = MagicMock()
        service.list_active_account_ids = AsyncMock(return_value={"gmail": {"ca_1"}})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=_composio("gmail", "gmail")),
            patch(f"{MODULE}.get_composio_service", return_value=service),
        ):
            result = await verify_user_integration(USER_ID, "gmail")

        assert result is IntegrationStatus.CREATED

    async def test_a_live_grant_with_an_orphaned_primary_does_not_promote(self, mock_repo):
        """A primary id naming no stored account resolves nothing, even with accounts present."""
        mock_repo.get_for_user = AsyncMock(
            return_value=_doc(
                "gmail",
                IntegrationStatus.CREATED,
                accounts=[
                    IntegrationAccount(
                        id="ca_2", connected_account_id="ca_1", label="other@example.com"
                    )
                ],
            )
        )
        service = MagicMock()
        service.list_active_account_ids = AsyncMock(return_value={"gmail": {"ca_1"}})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=_composio("gmail", "gmail")),
            patch(f"{MODULE}.get_composio_service", return_value=service),
        ):
            result = await verify_user_integration(USER_ID, "gmail")

        assert result is IntegrationStatus.CREATED

    async def test_another_accounts_live_grant_does_not_promote(self, mock_repo):
        """A sign-in nobody finished is live at the provider, but it is not the account GAIA acts as."""
        mock_repo.get_for_user = AsyncMock(return_value=_doc("gmail", IntegrationStatus.EXPIRED))
        service = MagicMock()
        service.list_active_account_ids = AsyncMock(return_value={"gmail": {"ca_unfinished"}})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=_composio("gmail", "gmail")),
            patch(f"{MODULE}.get_composio_service", return_value=service),
        ):
            result = await verify_user_integration(USER_ID, "gmail")

        assert result is IntegrationStatus.EXPIRED

    async def test_a_connected_row_is_never_demoted_on_a_negative_read(self, mock_repo):
        """A Composio outage reads every provider False; demoting on it would mass-expire live grants."""
        mock_repo.get_for_user = AsyncMock(return_value=_doc("gmail", IntegrationStatus.CONNECTED))
        service = MagicMock()
        service.list_active_account_ids = AsyncMock(return_value={"gmail": set()})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=_composio("gmail", "gmail")),
            patch(f"{MODULE}.get_composio_service", return_value=service),
        ):
            result = await verify_user_integration(USER_ID, "gmail")

        assert result is IntegrationStatus.CONNECTED


class TestVerifyMcp:
    async def test_a_dead_credential_expires_a_previously_connected_row(self, mock_repo):
        mock_repo.get_for_user = AsyncMock(
            return_value=_doc(
                "posthog",
                IntegrationStatus.CONNECTED,
                connected_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )
        store = MagicMock()
        store.are_connected = AsyncMock(return_value={"posthog": False})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=_auth_mcp("posthog")),
            patch(f"{MODULE}.MCPTokenStore", return_value=store) as store_cls,
        ):
            result = await verify_user_integration(USER_ID, "posthog")

        assert result is IntegrationStatus.EXPIRED
        store_cls.assert_called_once_with(USER_ID)
        store.are_connected.assert_awaited_once_with(["posthog"])
        mock_repo.announce_changed.assert_awaited_once_with(USER_ID, "posthog")
        mock_repo.publish_connected.assert_not_awaited()

    async def test_a_live_credential_becomes_connected(self, mock_repo):
        mock_repo.get_for_user = AsyncMock(return_value=_doc("posthog", IntegrationStatus.CREATED))
        store = MagicMock()
        store.are_connected = AsyncMock(return_value={"posthog": True})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=_auth_mcp("posthog")),
            patch(f"{MODULE}.MCPTokenStore", return_value=store),
        ):
            result = await verify_user_integration(USER_ID, "posthog")

        assert result is IntegrationStatus.CONNECTED
        mock_repo.record_verification.assert_awaited_once_with(
            USER_ID,
            "posthog",
            status=IntegrationStatus.CONNECTED,
            expected_status=IntegrationStatus.CREATED,
            expected_last_verified_at=None,
        )
        mock_repo.publish_connected.assert_awaited_once()
        mock_repo.announce_changed.assert_not_awaited()

    async def test_a_never_connected_mcp_stays_created(self, mock_repo):
        mock_repo.get_for_user = AsyncMock(return_value=_doc("posthog", IntegrationStatus.CREATED))
        store = MagicMock()
        store.are_connected = AsyncMock(return_value={"posthog": False})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=_auth_mcp("posthog")),
            patch(f"{MODULE}.MCPTokenStore", return_value=store),
        ):
            result = await verify_user_integration(USER_ID, "posthog")

        assert result is IntegrationStatus.CREATED

    async def test_a_stale_expired_recheck_does_not_announce_again(self, mock_repo):
        """An EXPIRED row re-verified stale rewrites the stamp but must not re-announce the expiry."""
        mock_repo.get_for_user = AsyncMock(
            return_value=_doc(
                "posthog",
                IntegrationStatus.EXPIRED,
                connected_at=datetime(2026, 1, 1, tzinfo=UTC),
                last_verified_at=datetime.now(UTC) - timedelta(hours=13),
            )
        )
        store = MagicMock()
        store.are_connected = AsyncMock(return_value={"posthog": False})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=_auth_mcp("posthog")),
            patch(f"{MODULE}.MCPTokenStore", return_value=store),
        ):
            result = await verify_user_integration(USER_ID, "posthog")

        assert result is IntegrationStatus.EXPIRED
        mock_repo.record_verification.assert_awaited_once()
        mock_repo.announce_changed.assert_not_awaited()
        mock_repo.publish_connected.assert_not_awaited()

    async def test_a_credential_map_missing_the_mcp_reads_as_dead(self, mock_repo):
        mock_repo.get_for_user = AsyncMock(
            return_value=_doc(
                "posthog",
                IntegrationStatus.CONNECTED,
                connected_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )
        store = MagicMock()
        store.are_connected = AsyncMock(return_value={})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=_auth_mcp("posthog")),
            patch(f"{MODULE}.MCPTokenStore", return_value=store),
        ):
            result = await verify_user_integration(USER_ID, "posthog")

        assert result is IntegrationStatus.EXPIRED


class TestVerifyGuards:
    async def test_an_unverifiable_provider_returns_stored_without_writing(self, mock_repo):
        """A provider that cannot be asked must not stamp a false verification."""
        mock_repo.get_for_user = AsyncMock(return_value=_doc("gmail", IntegrationStatus.CREATED))

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=_composio("gmail", "gmail")),
            patch(
                f"{MODULE}.get_composio_service",
                side_effect=RuntimeError("provider unavailable"),
            ),
        ):
            result = await verify_user_integration(USER_ID, "gmail")

        assert result is IntegrationStatus.CREATED
        mock_repo.record_verification.assert_not_awaited()

    async def test_a_callback_that_won_the_race_is_preserved(self, mock_repo):
        """The conditional write reports the callback's CONNECTED instead of overwriting it with the stale CREATED snapshot."""
        created = _doc("gmail", IntegrationStatus.CREATED)
        connected = _doc(
            "gmail",
            IntegrationStatus.CONNECTED,
            connected_at=datetime(2026, 6, 1, tzinfo=UTC),
            last_verified_at=datetime(2026, 6, 1, tzinfo=UTC),
        )
        mock_repo.get_for_user = AsyncMock(side_effect=[created, connected])
        mock_repo.record_verification = AsyncMock(return_value=False)
        service = MagicMock()
        # The provider denies, so the stale snapshot alone would stay CREATED;
        # only the re-read can surface the callback's CONNECTED.
        service.list_active_account_ids = AsyncMock(return_value={"gmail": set()})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=_composio("gmail", "gmail")),
            patch(f"{MODULE}.get_composio_service", return_value=service),
        ):
            result = await verify_user_integration(USER_ID, "gmail")

        assert result is IntegrationStatus.CONNECTED
        assert mock_repo.get_for_user.await_args_list[1].args == (USER_ID, "gmail")
        mock_repo.record_verification.assert_awaited_once_with(
            USER_ID,
            "gmail",
            status=IntegrationStatus.CREATED,
            expected_status=IntegrationStatus.CREATED,
            expected_last_verified_at=None,
        )
        mock_repo.invalidate_caches.assert_not_awaited()

    async def test_a_row_deleted_during_verification_reads_as_none(self, mock_repo):
        """The conditional write matches nothing and the re-read finds no row: the sweep must not count it verified."""
        created = _doc("gmail", IntegrationStatus.CREATED)
        mock_repo.get_for_user = AsyncMock(side_effect=[created, None])
        mock_repo.record_verification = AsyncMock(return_value=False)
        service = MagicMock()
        service.list_active_account_ids = AsyncMock(return_value={"gmail": set()})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=_composio("gmail", "gmail")),
            patch(f"{MODULE}.get_composio_service", return_value=service),
        ):
            result = await verify_user_integration(USER_ID, "gmail")

        assert result is None
        mock_repo.invalidate_caches.assert_not_awaited()

    async def test_a_stale_same_status_recheck_does_not_republish(self, mock_repo):
        """A CONNECTED row re-verified after the stale horizon rewrites the stamp but publishes nothing."""
        mock_repo.get_for_user = AsyncMock(
            return_value=_doc(
                "gmail",
                IntegrationStatus.CONNECTED,
                connected_at=datetime(2026, 1, 1, tzinfo=UTC),
                last_verified_at=datetime.now(UTC) - timedelta(hours=13),
            )
        )
        service = MagicMock()
        service.list_active_account_ids = AsyncMock(return_value={"gmail": {"ca_1"}})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=_composio("gmail", "gmail")),
            patch(f"{MODULE}.get_composio_service", return_value=service),
        ):
            result = await verify_user_integration(USER_ID, "gmail")

        assert result is IntegrationStatus.CONNECTED
        mock_repo.record_verification.assert_awaited_once()
        mock_repo.publish_connected.assert_not_awaited()
        mock_repo.announce_changed.assert_not_awaited()

    async def test_no_row_is_none_and_writes_nothing(self, mock_repo):
        mock_repo.get_for_user = AsyncMock(return_value=None)

        result = await verify_user_integration(USER_ID, "gmail")

        assert result is None
        mock_repo.record_verification.assert_not_awaited()

    async def test_a_fresh_same_status_skips_the_write(self, mock_repo):
        mock_repo.get_for_user = AsyncMock(
            return_value=_doc(
                "gmail",
                IntegrationStatus.CONNECTED,
                last_verified_at=datetime.now(UTC),
            )
        )
        service = MagicMock()
        service.list_active_account_ids = AsyncMock(return_value={"gmail": {"ca_1"}})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=_composio("gmail", "gmail")),
            patch(f"{MODULE}.get_composio_service", return_value=service),
        ):
            result = await verify_user_integration(USER_ID, "gmail")

        assert result is IntegrationStatus.CONNECTED
        mock_repo.record_verification.assert_not_awaited()

    async def test_an_unknown_catalogue_entry_keeps_the_stored_status(self, mock_repo):
        mock_repo.get_for_user = AsyncMock(return_value=_doc("mystery", IntegrationStatus.EXPIRED))

        with patch(f"{MODULE}.get_integration_by_id", return_value=None):
            result = await verify_user_integration(USER_ID, "mystery")

        assert result is IntegrationStatus.EXPIRED
        mock_repo.record_verification.assert_awaited_once_with(
            USER_ID,
            "mystery",
            status=IntegrationStatus.EXPIRED,
            expected_status=IntegrationStatus.EXPIRED,
            expected_last_verified_at=None,
        )

    async def test_an_internal_toolkit_is_not_an_auth_mcp(self, mock_repo):
        mock_repo.get_for_user = AsyncMock(return_value=_doc("core", IntegrationStatus.CREATED))
        internal = SimpleNamespace(
            id="core",
            managed_by="internal",
            provider="core",
            mcp_config=SimpleNamespace(requires_auth=True),
        )
        store = MagicMock()
        store.are_connected = AsyncMock(return_value={"core": True})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=internal),
            patch(f"{MODULE}.MCPTokenStore", return_value=store),
        ):
            result = await verify_user_integration(USER_ID, "core")

        assert result is IntegrationStatus.CREATED
        store.are_connected.assert_not_awaited()

    async def test_an_mcp_without_a_config_is_a_builtin(self, mock_repo):
        mock_repo.get_for_user = AsyncMock(return_value=_doc("bare", IntegrationStatus.CREATED))
        bare = SimpleNamespace(id="bare", managed_by="mcp", provider="bare", mcp_config=None)
        store = MagicMock()
        store.are_connected = AsyncMock(return_value={"bare": True})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=bare),
            patch(f"{MODULE}.MCPTokenStore", return_value=store),
        ):
            result = await verify_user_integration(USER_ID, "bare")

        assert result is IntegrationStatus.CREATED
        store.are_connected.assert_not_awaited()

    async def test_an_mcp_that_needs_no_auth_is_a_builtin(self, mock_repo):
        mock_repo.get_for_user = AsyncMock(return_value=_doc("open", IntegrationStatus.CREATED))
        open_mcp = SimpleNamespace(
            id="open",
            managed_by="mcp",
            provider="open",
            mcp_config=SimpleNamespace(requires_auth=False),
        )
        store = MagicMock()
        store.are_connected = AsyncMock(return_value={"open": True})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=open_mcp),
            patch(f"{MODULE}.MCPTokenStore", return_value=store),
        ):
            result = await verify_user_integration(USER_ID, "open")

        assert result is IntegrationStatus.CREATED
        store.are_connected.assert_not_awaited()

    async def test_a_verification_exactly_at_the_stale_horizon_rewrites(self, mock_repo):
        from app.services.integrations.integration_verifier import STALE_AFTER

        frozen = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)

        class FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return frozen

        mock_repo.get_for_user = AsyncMock(
            return_value=_doc(
                "gmail",
                IntegrationStatus.CONNECTED,
                last_verified_at=frozen - STALE_AFTER,
            )
        )
        service = MagicMock()
        service.list_active_account_ids = AsyncMock(return_value={"gmail": {"ca_1"}})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=_composio("gmail", "gmail")),
            patch(f"{MODULE}.get_composio_service", return_value=service),
            patch(f"{MODULE}.datetime", FrozenDateTime),
        ):
            result = await verify_user_integration(USER_ID, "gmail")

        assert result is IntegrationStatus.CONNECTED
        mock_repo.record_verification.assert_awaited_once_with(
            USER_ID,
            "gmail",
            status=IntegrationStatus.CONNECTED,
            expected_status=IntegrationStatus.CONNECTED,
            expected_last_verified_at=frozen - STALE_AFTER,
        )


class TestReconcile:
    async def test_a_failing_row_does_not_stop_the_sweep(self, mock_repo):
        rows = [
            _doc("gmail", IntegrationStatus.CREATED),
            _doc("slack", IntegrationStatus.CREATED),
        ]
        mock_repo.list_unverified = AsyncMock(return_value=rows)

        async def flaky(_user: str, _iid: str) -> IntegrationStatus:
            raise RuntimeError("provider down")

        with (
            patch(f"{MODULE}.verify_user_integration", side_effect=flaky),
            patch(f"{MODULE}.log") as mock_log,
        ):
            verified = await reconcile_stale_integrations(limit=5)

        assert verified == 0
        mock_log.warning.assert_called()

    async def test_the_sweep_verifies_each_row_for_its_owner_and_counts(self, mock_repo):
        from datetime import timedelta

        rows = [
            _doc("gmail", IntegrationStatus.CREATED),
            _doc("slack", IntegrationStatus.CREATED).model_copy(update={"user_id": "other-user"}),
            _doc("gmail", IntegrationStatus.CREATED).model_copy(update={"user_id": "other-user"}),
        ]
        mock_repo.list_unverified = AsyncMock(return_value=rows)

        with patch(
            f"{MODULE}.verify_user_integration",
            new_callable=AsyncMock,
            return_value=IntegrationStatus.CONNECTED,
        ) as verify:
            before = datetime.now(UTC)
            verified = await reconcile_stale_integrations(limit=7, stale_after=timedelta(hours=1))
            after = datetime.now(UTC)

        assert verified == 3
        assert {c.args for c in verify.await_args_list} == {
            (USER_ID, "gmail"),
            ("other-user", "slack"),
            ("other-user", "gmail"),
        }
        kwargs = last_await(mock_repo.list_unverified).kwargs
        assert kwargs["limit"] == 7
        assert before - timedelta(hours=1) <= kwargs["before"] <= after - timedelta(hours=1)
        assert kwargs["before"].tzinfo is UTC

    async def test_the_sweep_does_not_count_rows_with_no_record(self, mock_repo):
        rows = [
            _doc("gmail", IntegrationStatus.CREATED),
            _doc("slack", IntegrationStatus.CREATED),
        ]
        mock_repo.list_unverified = AsyncMock(return_value=rows)

        async def sometimes(user_id: str, integration_id: str) -> IntegrationStatus | None:
            return IntegrationStatus.CONNECTED if integration_id == "gmail" else None

        with patch(f"{MODULE}.verify_user_integration", side_effect=sometimes):
            verified = await reconcile_stale_integrations(limit=5)

        assert verified == 1

    async def test_the_sweep_defaults_to_the_shipped_horizon_and_limit(self, mock_repo):
        from datetime import timedelta

        mock_repo.list_unverified = AsyncMock(return_value=[])

        with patch(f"{MODULE}.verify_user_integration", new_callable=AsyncMock, return_value=None):
            before = datetime.now(UTC)
            verified = await reconcile_stale_integrations()
            after = datetime.now(UTC)

        assert verified == 0
        kwargs = last_await(mock_repo.list_unverified).kwargs
        assert kwargs["limit"] == 500
        assert kwargs["exclude"] == []
        assert before - timedelta(hours=12) <= kwargs["before"] <= after - timedelta(hours=12)

    async def test_failed_rows_do_not_starve_later_pages(self, mock_repo):
        page1 = [
            _doc("gmail", IntegrationStatus.CREATED),
            _doc("slack", IntegrationStatus.CREATED),
        ]
        page2 = [
            _doc("notion", IntegrationStatus.CREATED).model_copy(update={"user_id": "other-user"})
        ]
        pages = [page1, page2]
        seen_excludes: list[list[tuple[str, str]]] = []

        async def next_page(**kwargs):
            seen_excludes.append(list(kwargs["exclude"]))
            return pages.pop(0)

        mock_repo.list_unverified = AsyncMock(side_effect=next_page)

        async def flaky(user_id: str, integration_id: str) -> IntegrationStatus | None:
            if integration_id in {"gmail", "slack"}:
                raise RuntimeError("provider down")
            return IntegrationStatus.CONNECTED

        with patch(f"{MODULE}.verify_user_integration", side_effect=flaky):
            verified = await reconcile_stale_integrations(limit=2)

        assert verified == 1
        assert seen_excludes[1] == [(USER_ID, "gmail"), (USER_ID, "slack")]
