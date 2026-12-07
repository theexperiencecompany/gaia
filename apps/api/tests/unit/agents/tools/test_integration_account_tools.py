"""The account tools through the real tool, the real lifecycle service and match_account.

The account repository, Composio, the trigger registries and analytics are the mocked seams.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from functools import partial
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.runnables import RunnableConfig
from pydantic import ValidationError
import pytest

from app.agents.tools.integration_account_tools import (
    disconnect_integration,
    rename_integration_account,
    set_primary_integration_account,
)
from app.constants.integrations import IntegrationStatus
from app.models.integration_models import IntegrationAccount, UserIntegrationDocument
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import (
    IntegrationAccountRenamed,
    IntegrationDisconnected,
)
from tests.integration_account_factories import (
    make_integration_account,
    make_integration_record,
    provider_account_id,
    with_nickname,
)

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
CONFIG: RunnableConfig = {"metadata": {"user_id": USER_ID}}
LIFECYCLE = "app.services.integrations.integration_account_lifecycle"
TOOLS = "app.agents.tools.integration_account_tools"

_record = partial(make_integration_record, user_id=USER_ID, integration_id="googlecalendar")


@dataclass(frozen=True)
class Seams:
    get_record: AsyncMock
    save: AsyncMock
    name: AsyncMock
    capture: MagicMock
    workflow_triggers: AsyncMock
    revoke: AsyncMock
    disconnect_all: AsyncMock
    disconnect_one_connection: AsyncMock
    tool_capture: MagicMock
    pause_watches: AsyncMock


async def _persist(
    user_id: str,
    integration_id: str,
    accounts: list[IntegrationAccount],
    primary_account_id: str | None,
) -> UserIntegrationDocument:
    return make_integration_record(
        *accounts, user_id=user_id, integration_id=integration_id, primary=primary_account_id
    )


@pytest.fixture
def seams() -> Iterator[Seams]:
    with (
        patch(f"{LIFECYCLE}.get_account_record", AsyncMock(return_value=None)) as get_record,
        patch(f"{LIFECYCLE}.save_accounts", AsyncMock(side_effect=_persist)) as save,
        patch(f"{LIFECYCLE}.set_account_nickname", AsyncMock()) as name,
        patch(f"{LIFECYCLE}.capture") as capture,
        patch(f"{LIFECYCLE}.TriggerService") as trigger_service,
        patch(f"{LIFECYCLE}.resync_subscriptions_for_trigger_names", AsyncMock()),
        patch(f"{LIFECYCLE}.get_composio_service") as composio,
        patch(f"{LIFECYCLE}.disconnect_integration", AsyncMock()) as disconnect_all,
        patch(
            f"{TOOLS}.integration_connection_service.disconnect_integration", AsyncMock()
        ) as disconnect_one_connection,
        patch(f"{TOOLS}.capture") as tool_capture,
        patch(f"{LIFECYCLE}.pause_watches_for_expired_account", AsyncMock()) as pause_watches,
        patch("app.agents.tools.core.mutations.log"),
    ):
        name.side_effect = lambda _u, _i, account_id, nickname: with_nickname(
            get_record.return_value, account_id, nickname
        )
        trigger_service.resync_user_workflow_triggers = AsyncMock()
        composio.return_value.delete_connected_account = AsyncMock()
        yield Seams(
            get_record=get_record,
            save=save,
            name=name,
            capture=capture,
            workflow_triggers=trigger_service.resync_user_workflow_triggers,
            revoke=composio.return_value.delete_connected_account,
            disconnect_all=disconnect_all,
            disconnect_one_connection=disconnect_one_connection,
            tool_capture=tool_capture,
            pause_watches=pause_watches,
        )


def _two_calendars() -> UserIntegrationDocument:
    return _record(
        make_integration_account("ca_1", label="Google Calendar account 1"),
        make_integration_account(
            "ca_2", label="Google Calendar account 2", identity={"email": "me@gmail.com"}
        ),
    )


async def _rename(account: str, name: str, config: RunnableConfig = CONFIG) -> str:
    return await rename_integration_account.ainvoke(
        {"integration_id": "googlecalendar", "account": account, "name": name}, config=config
    )


class TestRenameIntegrationAccount:
    async def test_a_generic_account_gets_the_name_given(self, seams: Seams) -> None:
        seams.get_record.return_value = _two_calendars()

        result = await _rename("Google Calendar account 2", "Personal")

        assert result == "Renamed Google Calendar account 2 to Personal."
        seams.name.assert_awaited_once_with(USER_ID, "googlecalendar", "ca_2", "Personal")
        # One account is written in place, never the whole list another rename may be writing.
        seams.save.assert_not_awaited()
        seams.capture.assert_called_once_with(
            UserId(USER_ID),
            IntegrationAccountRenamed(integration_id="googlecalendar", cleared=False),
        )

    async def test_the_account_can_be_named_by_its_identity(self, seams: Seams) -> None:
        seams.get_record.return_value = _two_calendars()

        result = await _rename("ME@gmail.com", "Personal")

        assert result == "Renamed Google Calendar account 2 to Personal."

    async def test_an_empty_name_clears_it_and_says_what_shows_instead(self, seams: Seams) -> None:
        seams.get_record.return_value = _record(
            make_integration_account("ca_1", label="work@acme.com", nickname="Work")
        )

        result = await _rename("Work", "")

        assert result == "Cleared the name; the account shows as work@acme.com again."
        seams.name.assert_awaited_once_with(USER_ID, "googlecalendar", "ca_1", None)

    async def test_an_unknown_account_lists_the_real_names_and_changes_nothing(
        self, seams: Seams
    ) -> None:
        seams.get_record.return_value = _two_calendars()

        result = await _rename("Work", "Office")

        assert result == (
            "Error: No googlecalendar account is named 'Work' "
            "Fix: Use one of: Google Calendar account 1, Google Calendar account 2"
        )
        seams.name.assert_not_awaited()
        seams.capture.assert_not_called()

    async def test_an_integration_with_no_accounts_is_refused(self, seams: Seams) -> None:
        result = await _rename("Work", "Office")

        assert result == (
            "Error: The user has no connected googlecalendar accounts "
            "Fix: Check the integration_id against the connected integrations list"
        )
        seams.get_record.assert_awaited_once_with(USER_ID, "googlecalendar")

    async def test_an_integration_without_accounts_support_is_refused(self, seams: Seams) -> None:
        result = await rename_integration_account.ainvoke(
            {"integration_id": "deepwiki", "account": "x", "name": "y"}, config=CONFIG
        )

        assert result == "Error: This integration does not support multiple accounts"
        seams.get_record.assert_not_awaited()

    async def test_a_run_without_a_user_is_refused(self, seams: Seams) -> None:
        result = await _rename("Work", "Office", config={"metadata": {}})

        assert result == "Error: user authentication required."
        seams.get_record.assert_not_awaited()

    async def test_a_name_over_the_limit_is_rejected_before_anything_runs(
        self, seams: Seams
    ) -> None:
        with pytest.raises(ValidationError):
            await _rename("Google Calendar account 2", "x" * 61)

        seams.get_record.assert_not_awaited()


def _work_and_personal() -> UserIntegrationDocument:
    return _record(
        make_integration_account("ca_1", label="me@gmail.com", nickname="Personal"),
        make_integration_account("ca_2", label="work@acme.com"),
        primary="ca_1",
    )


class TestSetPrimaryIntegrationAccount:
    async def test_an_integration_with_no_accounts_is_refused_by_name(self, seams: Seams) -> None:
        result = await set_primary_integration_account.ainvoke(
            {"integration_id": "googlecalendar", "account": "Work"}, config=CONFIG
        )

        assert result == (
            "Error: The user has no connected googlecalendar accounts "
            "Fix: Check the integration_id against the connected integrations list"
        )
        seams.save.assert_not_awaited()

    async def test_the_named_account_becomes_primary(self, seams: Seams) -> None:
        seams.get_record.return_value = _work_and_personal()

        result = await set_primary_integration_account.ainvoke(
            {"integration_id": "googlecalendar", "account": "WORK@acme.com"}, config=CONFIG
        )

        assert result == "work@acme.com is now the default googlecalendar account."
        assert {c.args for c in seams.get_record.await_args_list} == {(USER_ID, "googlecalendar")}
        seams.save.assert_awaited_once_with(
            USER_ID, "googlecalendar", seams.get_record.return_value.accounts, "ca_2"
        )
        seams.workflow_triggers.assert_awaited_once()
        seams.name.assert_not_awaited()

    async def test_an_expired_account_cannot_become_primary(self, seams: Seams) -> None:
        seams.get_record.return_value = _record(
            make_integration_account("ca_1"),
            make_integration_account("ca_2", IntegrationStatus.EXPIRED),
        )

        result = await set_primary_integration_account.ainvoke(
            {"integration_id": "googlecalendar", "account": "ca_2@acme.com"}, config=CONFIG
        )

        assert result == "Error: Reconnect this account before making it primary"
        seams.save.assert_not_awaited()

    async def test_an_unknown_account_lists_the_real_names(self, seams: Seams) -> None:
        seams.get_record.return_value = _work_and_personal()

        result = await set_primary_integration_account.ainvoke(
            {"integration_id": "googlecalendar", "account": "School"}, config=CONFIG
        )

        assert result == (
            "Error: No googlecalendar account is named 'School' "
            "Fix: Use one of: Personal, work@acme.com"
        )
        seams.save.assert_not_awaited()


async def _disconnect(integration_id: str, account: str | None = None) -> str:
    args: dict[str, object] = {"integration_id": integration_id}
    if account is not None:
        args["account"] = account
    return await disconnect_integration.ainvoke(args, config=CONFIG)


class TestDisconnectIntegration:
    async def test_the_named_account_is_revoked_and_the_rest_stay(self, seams: Seams) -> None:
        seams.get_record.return_value = _work_and_personal()

        result = await _disconnect("googlecalendar", "Personal")

        assert (
            result == 'Disconnected Personal. Still connected: "work@acme.com" (id ca_2, default).'
        )
        assert {c.args for c in seams.get_record.await_args_list} == {(USER_ID, "googlecalendar")}
        seams.revoke.assert_awaited_once_with(provider_account_id("ca_1"))
        seams.save.assert_awaited_once()
        assert seams.save.await_args.args[2:] == (
            [seams.get_record.return_value.accounts[1]],
            "ca_2",
        )
        seams.disconnect_all.assert_not_awaited()
        seams.pause_watches.assert_awaited_once_with(
            USER_ID, "googlecalendar", "ca_1", integration_expired=False
        )

    async def test_every_account_left_is_named_with_its_tags(self, seams: Seams) -> None:
        seams.get_record.return_value = _record(
            make_integration_account("ca_1", label="work@acme.com"),
            make_integration_account("ca_2", label="me@gmail.com"),
            make_integration_account("ca_3", IntegrationStatus.EXPIRED, label="old@acme.com"),
            primary="ca_1",
        )

        result = await _disconnect("googlecalendar", "me@gmail.com")

        assert result == (
            'Disconnected me@gmail.com. Still connected: "work@acme.com" (id ca_1, default), '
            '"old@acme.com" (id ca_3, expired).'
        )

    async def test_with_several_accounts_and_none_named_nothing_is_removed(
        self, seams: Seams
    ) -> None:
        seams.get_record.return_value = _work_and_personal()

        result = await _disconnect("googlecalendar")

        assert result == (
            "Error: The user has 2 googlecalendar accounts Fix: Pass account as one of: "
            "Personal, work@acme.com, or ask the user which one"
        )
        seams.revoke.assert_not_awaited()
        seams.disconnect_all.assert_not_awaited()

    async def test_the_only_account_goes_without_being_named_and_disconnects_it(
        self, seams: Seams
    ) -> None:
        seams.get_record.return_value = _record(make_integration_account("ca_1"))

        result = await _disconnect("googlecalendar")

        assert result == (
            "Disconnected ca_1@acme.com, the only googlecalendar account, "
            "so googlecalendar is no longer connected."
        )
        seams.disconnect_all.assert_awaited_once_with(USER_ID, "googlecalendar")
        seams.revoke.assert_not_awaited()

    @pytest.mark.regression
    async def test_an_added_integration_never_authorized_is_removed_from_the_workspace(
        self, seams: Seams
    ) -> None:
        with patch(
            f"{TOOLS}.integration_connection_service.remove_from_workspace",
            AsyncMock(return_value=True),
        ) as remove:
            result = await _disconnect("googlecalendar")

        assert result == "Removed googlecalendar; it had no connected account."
        remove.assert_awaited_once_with(USER_ID, "googlecalendar")
        seams.disconnect_all.assert_not_awaited()
        seams.tool_capture.assert_not_called()

    async def test_an_integration_not_in_the_workspace_says_so(self, seams: Seams) -> None:
        with patch(
            f"{TOOLS}.integration_connection_service.remove_from_workspace",
            AsyncMock(return_value=False),
        ):
            result = await _disconnect("googlecalendar")

        assert result == (
            "Error: googlecalendar is not in the user's integrations "
            "Fix: Check the integration_id against find_integrations"
        )

    async def test_naming_an_account_of_an_unconnected_integration_removes_nothing(
        self, seams: Seams
    ) -> None:
        with patch(
            f"{TOOLS}.integration_connection_service.remove_from_workspace", AsyncMock()
        ) as remove:
            result = await _disconnect("googlecalendar", "Work")

        assert result.startswith("Error: The user has no connected googlecalendar accounts")
        remove.assert_not_awaited()

    async def test_an_unknown_account_removes_nothing(self, seams: Seams) -> None:
        seams.get_record.return_value = _work_and_personal()

        result = await _disconnect("googlecalendar", "School")

        assert result.startswith("Error: No googlecalendar account is named 'School'")
        seams.revoke.assert_not_awaited()

    async def test_a_single_connection_integration_is_disconnected_whole(
        self, seams: Seams
    ) -> None:
        result = await _disconnect("deepwiki")

        assert result == "Disconnected deepwiki."
        seams.disconnect_one_connection.assert_awaited_once_with(USER_ID, "deepwiki")
        seams.tool_capture.assert_called_once_with(
            UserId(USER_ID), IntegrationDisconnected(integration_id="deepwiki")
        )
        seams.get_record.assert_not_awaited()

    async def test_a_single_connection_integration_takes_no_account(self, seams: Seams) -> None:
        result = await _disconnect("deepwiki", "Work")

        assert result == (
            "Error: deepwiki has one connection, not separate accounts "
            "Fix: Omit account to disconnect it"
        )
        seams.disconnect_one_connection.assert_not_awaited()

    async def test_an_unknown_integration_says_so(self, seams: Seams) -> None:
        seams.disconnect_one_connection.side_effect = ValueError("Integration nope not found")

        result = await _disconnect("nope")

        assert result == "Error: Integration nope not found Fix: Check the integration_id"
        seams.tool_capture.assert_not_called()
