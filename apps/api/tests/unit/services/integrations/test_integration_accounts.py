"""Which account a call means: status derivation, primary choice, name matching, primary resolution."""

from collections.abc import Iterator
from functools import partial
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from tests.integration_account_factories import (
    make_integration_account,
    make_integration_record,
    provider_account_id,
)

from app.constants.error_codes import INTEGRATION_NOT_CONNECTED
from app.constants.integrations import IntegrationStatus
from app.services.integrations.integration_accounts import (
    append_account_if_absent,
    derive_status,
    event_account,
    list_account_records,
    match_account,
    pick_primary,
    primary_connected_account_id,
    set_account_nickname,
    toolkit_not_connected,
    transition_account,
)
from app.services.triggers.base import primary_account_for_trigger
from app.utils.errors import AppError, IntegrationNotConnectedError
from app.utils.exceptions import TriggerRegistrationError

USER_ID = "u1"


_record = partial(make_integration_record, user_id=USER_ID, integration_id="gmail")


@pytest.fixture
def repo() -> Iterator[MagicMock]:
    with patch(
        "app.services.integrations.integration_accounts.user_integration_repository"
    ) as repository:
        repository.get_for_user = AsyncMock(return_value=None)
        yield repository


class TestDeriveStatus:
    def test_one_live_account_keeps_the_integration_connected(self) -> None:
        assert (
            derive_status(
                [
                    make_integration_account("a", IntegrationStatus.EXPIRED),
                    make_integration_account("b"),
                ]
            )
            == "connected"
        )

    def test_every_account_dead_expires_the_integration(self) -> None:
        assert (
            derive_status(
                [
                    make_integration_account("a", IntegrationStatus.EXPIRED),
                    make_integration_account("b", IntegrationStatus.EXPIRED),
                ]
            )
            == "expired"
        )

    def test_no_accounts_is_still_pending(self) -> None:
        assert derive_status([]) == "created"


class TestPickPrimary:
    def test_the_current_primary_survives_while_it_exists(self) -> None:
        assert (
            pick_primary([make_integration_account("a"), make_integration_account("b")], "b") == "b"
        )

    def test_a_gone_primary_falls_to_the_oldest_live_account(self) -> None:
        accounts = [
            make_integration_account("a", IntegrationStatus.EXPIRED),
            make_integration_account("b"),
            make_integration_account("c"),
        ]

        assert pick_primary(accounts, "gone") == "b"

    def test_with_nothing_live_the_oldest_account_holds_the_slot(self) -> None:
        """The user still needs one account to reconnect and default to."""
        assert (
            pick_primary(
                [
                    make_integration_account("a", IntegrationStatus.EXPIRED),
                    make_integration_account("b", IntegrationStatus.EXPIRED),
                ],
                None,
            )
            == "a"
        )

    def test_no_accounts_no_primary(self) -> None:
        assert pick_primary([], "a") is None


class TestMatchAccount:
    @pytest.mark.parametrize("name", ["Work", "ca_1@acme.com", "boss@corp.com", "  WORK ", "ca_1"])
    def test_id_label_nickname_and_identity_values_all_name_the_account(self, name: str) -> None:
        record = _record(
            make_integration_account("ca_1", nickname="Work", identity={"email": "boss@corp.com"}),
            make_integration_account("ca_2"),
        )

        account = match_account(record, name)

        assert account is not None
        assert account.id == "ca_1"

    @pytest.mark.parametrize("name", ["someone@else.com", provider_account_id("ca_1")])
    def test_an_unknown_name_or_the_providers_id_matches_nothing(self, name: str) -> None:
        """The agent only ever sees GAIA's id; the provider's id is not a name for the account."""
        assert match_account(_record(make_integration_account("ca_1")), name) is None


class TestPrimaryConnectedAccountId:
    async def test_it_is_the_primary_of_the_toolkits_integration(self, repo: MagicMock) -> None:
        repo.get_for_user.return_value = _record(
            make_integration_account("ca_1"), make_integration_account("ca_2"), primary="ca_2"
        )

        assert await primary_connected_account_id(USER_ID, "GMAIL") == provider_account_id("ca_2")
        repo.get_for_user.assert_awaited_once_with(USER_ID, "gmail")

    async def test_no_accounts_is_the_reconnect_error(self, repo: MagicMock) -> None:
        # Typed so the Composio tool wrapper can answer it with the connect card.
        with pytest.raises(IntegrationNotConnectedError) as exc:
            await primary_connected_account_id(USER_ID, "GMAIL")

        assert exc.value.status_code == 403
        assert exc.value.to_dict() == {
            "message": "Gmail is not connected. Reconnect it to continue.",
            "why": "This integration has no connected account",
            "fix": "Reconnect Gmail",
            "code": INTEGRATION_NOT_CONNECTED,
            # The web's Reconnect starts this integration's connect flow from it.
            "integration_id": "gmail",
            "toolkit": "GMAIL",
        }
        assert exc.value.grant_died is False

    async def test_an_expired_primary_is_named_in_the_reconnect_error(
        self, repo: MagicMock
    ) -> None:
        """Another account may still work, but the default cannot quietly switch to it."""
        repo.get_for_user.return_value = _record(
            make_integration_account("ca_1", IntegrationStatus.EXPIRED),
            make_integration_account("ca_2"),
        )

        with pytest.raises(AppError) as exc:
            await primary_connected_account_id(USER_ID, "GMAIL")

        assert exc.value.code == INTEGRATION_NOT_CONNECTED
        assert exc.value.public == {"toolkit": "GMAIL", "integration_id": "gmail"}
        assert exc.value.why == "The primary Gmail account (ca_1@acme.com) expired"

    async def test_an_unknown_toolkit_is_a_server_error(self, repo: MagicMock) -> None:
        with pytest.raises(AppError) as exc:
            await primary_connected_account_id(USER_ID, "NOT_A_TOOLKIT")

        assert exc.value == AppError(
            message="Unknown Composio toolkit: NOT_A_TOOLKIT",
            why="No registered integration matches this toolkit slug",
            status_code=500,
            meta={"toolkit": "NOT_A_TOOLKIT"},
        )
        repo.get_for_user.assert_not_awaited()


class TestSetAccountNickname:
    async def test_it_names_that_account_on_that_users_record(
        self, repo: MagicMock, fake_redis: object
    ) -> None:
        named = _record(make_integration_account("ca_1", nickname="Work"))
        repo.set_account_nickname = AsyncMock(return_value=named)

        assert await set_account_nickname(USER_ID, "gmail", "ca_1", "Work") is named
        repo.set_account_nickname.assert_awaited_once_with(USER_ID, "gmail", "ca_1", "Work")


class TestAppendAndTransitionAccount:
    async def test_an_append_delegates_the_account_to_the_repository(
        self, repo: MagicMock, fake_redis: object
    ) -> None:
        account = make_integration_account("ca_1")
        saved = _record(account)
        repo.append_account_if_absent = AsyncMock(return_value=saved)

        assert await append_account_if_absent(USER_ID, "gmail", account) is saved
        repo.append_account_if_absent.assert_awaited_once_with(USER_ID, "gmail", account)

    async def test_a_transition_delegates_guard_and_updates_to_the_repository(
        self, repo: MagicMock, fake_redis: object
    ) -> None:
        saved = _record(make_integration_account("ca_1"))
        repo.transition_account = AsyncMock(return_value=saved)
        guard = {"status": {"$ne": IntegrationStatus.CONNECTED}}
        updates = {"status": IntegrationStatus.CONNECTED, "expired_at": None}

        result = await transition_account(USER_ID, "gmail", "ca_1", guard=guard, updates=updates)

        assert result is saved
        repo.transition_account.assert_awaited_once_with(
            USER_ID, "gmail", "ca_1", guard=guard, updates=updates
        )


class TestListAccountRecords:
    async def test_every_integration_with_an_account_is_listed_and_empty_ones_are_not(
        self, repo: MagicMock
    ) -> None:
        one = _record(make_integration_account("ca_1"))
        several = _record(make_integration_account("ca_2"), make_integration_account("ca_3"))
        empty = _record()
        repo.list_for_user = AsyncMock(return_value=[one, empty, several])

        assert await list_account_records(USER_ID) == [one, several]
        repo.list_for_user.assert_awaited_once_with(USER_ID)


class TestEventAccount:
    """The event names the provider account; GAIA tags it with its own id, and a name when needed."""

    async def test_an_event_on_one_of_several_accounts_carries_its_id_and_name(
        self, repo: MagicMock
    ) -> None:
        repo.get_for_user.return_value = _record(
            make_integration_account("ca_1"), make_integration_account("ca_2", nickname="Personal")
        )

        tagged = await event_account(
            USER_ID, "GMAIL_NEW_GMAIL_MESSAGE", provider_account_id("ca_2")
        )

        assert tagged == {"gaia_account_id": "ca_2", "gaia_account": "Personal"}
        repo.get_for_user.assert_awaited_once_with(USER_ID, "gmail")

    async def test_a_single_account_carries_its_id_but_needs_no_name(self, repo: MagicMock) -> None:
        repo.get_for_user.return_value = _record(make_integration_account("ca_1"))

        tagged = await event_account(
            USER_ID, "GMAIL_NEW_GMAIL_MESSAGE", provider_account_id("ca_1")
        )

        assert tagged == {"gaia_account_id": "ca_1"}

    async def test_an_untracked_or_gaia_id_is_not_guessed(self, repo: MagicMock) -> None:
        """The event carries the provider's id; GAIA's own id must not match it."""
        repo.get_for_user.return_value = _record(
            make_integration_account("ca_1"), make_integration_account("ca_2")
        )

        assert await event_account(USER_ID, "GMAIL_NEW_GMAIL_MESSAGE", "ca_gone") is None
        assert await event_account(USER_ID, "GMAIL_NEW_GMAIL_MESSAGE", "ca_1") is None

    async def test_a_trigger_of_no_known_integration_is_not_looked_up(
        self, repo: MagicMock
    ) -> None:
        assert await event_account(USER_ID, "WEATHER_ALERT", "ca_1") is None
        repo.get_for_user.assert_not_awaited()


class TestPrimaryAccountForTrigger:
    async def test_workflow_triggers_register_on_the_slugs_integration_primary(self) -> None:
        with patch(
            "app.services.triggers.base.primary_connected_account_id",
            AsyncMock(return_value="ca_primary"),
        ) as resolve:
            account = await primary_account_for_trigger(USER_ID, "GITHUB_COMMIT_EVENT")

        assert account == "ca_primary"
        resolve.assert_awaited_once_with(USER_ID, "GITHUB")

    async def test_a_slug_no_integration_owns_fails_registration(self) -> None:
        with pytest.raises(TriggerRegistrationError):
            await primary_account_for_trigger(USER_ID, "WEATHER_ALERT")


class TestToolkitNotConnected:
    def test_a_toolkit_with_no_gaia_integration_is_named_after_itself(self) -> None:
        error = toolkit_not_connected("NOT_A_TOOLKIT", "gone", meta={"cause": "404"})

        assert (error.integration_id, error.integration_name) == ("not_a_toolkit", "NOT_A_TOOLKIT")
        assert error.meta == {"cause": "404"}
