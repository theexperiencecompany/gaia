"""Promoting, renaming and removing one of a user's accounts on a Composio integration.

The account repository, Composio client, trigger registries and analytics are
the mocked seams; every decision in between is the real lifecycle service.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from functools import partial
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
from tests.integration_account_factories import (
    make_integration_account,
    make_integration_record,
    provider_account_id,
    with_nickname,
)

from app.constants.integrations import AccountConnectOutcome, IntegrationStatus
from app.models.integration_models import (
    IntegrationAccount,
    UserIntegrationDocument,
)
from app.services.integrations.integration_account_lifecycle import (
    AccountConnected,
    composio_integration,
    record_connected_account,
    remove_account,
    update_account,
)
from app.services.triggers.subscription_service import AccountScope
from app.utils.errors import AppError
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import (
    IntegrationAccountAdded,
    IntegrationAccountRemoved,
    IntegrationAccountRenamed,
    IntegrationPrimaryChanged,
)

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
LIFECYCLE = "app.services.integrations.integration_account_lifecycle"
GMAIL_WORKFLOW_TRIGGERS = ["gmail_new_message", "gmail_email_sent", "gmail_poll_inbox"]


_record = partial(make_integration_record, user_id=USER_ID, integration_id="gmail")


async def _persist(
    user_id: str,
    integration_id: str,
    accounts: list[IntegrationAccount],
    primary_account_id: str | None,
) -> UserIntegrationDocument:
    return UserIntegrationDocument(
        user_id=user_id,
        integration_id=integration_id,
        accounts=accounts,
        primary_account_id=primary_account_id,
    )


@dataclass(frozen=True)
class Seams:
    get_record: AsyncMock
    save: AsyncMock
    name: AsyncMock
    capture: MagicMock
    workflow_triggers: AsyncMock
    subscriptions: AsyncMock
    composio: MagicMock
    disconnect: AsyncMock


@pytest.fixture
def seams() -> Iterator[Seams]:
    composio = MagicMock()
    composio.delete_connected_account = AsyncMock()
    with (
        patch(f"{LIFECYCLE}.get_account_record", AsyncMock(return_value=None)) as get_record,
        patch(f"{LIFECYCLE}.save_accounts", AsyncMock(side_effect=_persist)) as save,
        patch(f"{LIFECYCLE}.set_account_nickname", AsyncMock()) as name,
        patch(f"{LIFECYCLE}.capture") as capture,
        patch(f"{LIFECYCLE}.TriggerService") as trigger_service,
        patch(f"{LIFECYCLE}.resync_subscriptions_for_trigger_names", AsyncMock()) as subscriptions,
        patch(f"{LIFECYCLE}.get_composio_service", return_value=composio),
        patch(f"{LIFECYCLE}.disconnect_integration", AsyncMock()) as disconnect,
    ):
        name.side_effect = lambda _u, _i, account_id, nickname: with_nickname(
            get_record.return_value, account_id, nickname
        )
        trigger_service.resync_user_workflow_triggers = AsyncMock()
        yield Seams(
            get_record=get_record,
            save=save,
            name=name,
            capture=capture,
            workflow_triggers=trigger_service.resync_user_workflow_triggers,
            subscriptions=subscriptions,
            composio=composio,
            disconnect=disconnect,
        )


def _assert_triggers_resynced(seams: Seams) -> None:
    seams.workflow_triggers.assert_awaited_once_with(USER_ID, GMAIL_WORKFLOW_TRIGGERS)
    # A primary change resumes only watches on every account; another account's stay as they are.
    seams.subscriptions.assert_awaited_once_with(
        USER_ID, set(GMAIL_WORKFLOW_TRIGGERS), AccountScope(account_id=None, every_account=True)
    )


class TestComposioIntegration:
    def test_a_non_composio_integration_is_refused(self) -> None:
        with pytest.raises(AppError) as exc:
            composio_integration("deepwiki")

        assert exc.value == AppError(
            message="This integration does not support multiple accounts",
            status_code=404,
            meta={"integration_id": "deepwiki"},
        )


class TestUpdateAccount:
    @pytest.mark.parametrize("record", [None, _record()], ids=["no_record", "no_accounts"])
    async def test_an_integration_without_accounts_is_404(
        self, seams: Seams, record: UserIntegrationDocument | None
    ) -> None:
        seams.get_record.return_value = record

        with pytest.raises(AppError) as exc:
            await update_account(
                USER_ID, "gmail", "ca_1", nickname=None, rename=False, make_primary=False
            )

        assert exc.value == AppError(
            message="This integration has no connected accounts",
            status_code=404,
            meta={"integration_id": "gmail"},
        )
        seams.get_record.assert_awaited_once_with(USER_ID, "gmail")

    async def test_with_no_change_requested_the_record_comes_back_unsaved(
        self, seams: Seams
    ) -> None:
        record = _record(make_integration_account("ca_1"))
        seams.get_record.return_value = record

        result = await update_account(
            USER_ID, "gmail", "ca_1", nickname=None, rename=False, make_primary=False
        )

        assert result is record
        seams.get_record.assert_awaited_once_with(USER_ID, "gmail")
        seams.save.assert_not_awaited()

    async def test_an_unknown_account_is_404(self, seams: Seams) -> None:
        seams.get_record.return_value = _record(make_integration_account("ca_1"))

        with pytest.raises(AppError) as exc:
            await update_account(
                USER_ID, "gmail", "ca_nope", nickname="Work", rename=True, make_primary=False
            )

        assert exc.value == AppError(
            message="Account not found on this integration",
            status_code=404,
            meta={"integration_id": "gmail", "account": "ca_nope"},
        )
        seams.save.assert_not_awaited()

    async def test_an_expired_account_cannot_become_primary(self, seams: Seams) -> None:
        seams.get_record.return_value = _record(
            make_integration_account("ca_1"),
            make_integration_account("ca_2", IntegrationStatus.EXPIRED),
        )

        with pytest.raises(AppError) as exc:
            await update_account(
                USER_ID, "gmail", "ca_2", nickname=None, rename=False, make_primary=True
            )

        assert exc.value == AppError(
            message="Reconnect this account before making it primary",
            status_code=409,
            meta={"integration_id": "gmail"},
        )
        seams.save.assert_not_awaited()
        seams.workflow_triggers.assert_not_awaited()

    async def test_promoting_an_account_saves_it_primary_and_moves_the_triggers(
        self, seams: Seams
    ) -> None:
        record = _record(make_integration_account("ca_1"), make_integration_account("ca_2"))
        seams.get_record.return_value = record

        with patch(
            "app.services.integrations.integration_account_lifecycle.purge_doc_create_claims",
            new_callable=AsyncMock,
        ) as purge_claims:
            result = await update_account(
                USER_ID, "gmail", "ca_2", nickname=None, rename=False, make_primary=True
            )

        assert result.primary_account_id == "ca_2"
        purge_claims.assert_awaited_once_with(USER_ID, "gmail")
        assert seams.get_record.await_args_list == [call(USER_ID, "gmail")] * 2
        seams.save.assert_awaited_once_with(USER_ID, "gmail", record.accounts, "ca_2")
        _assert_triggers_resynced(seams)
        seams.capture.assert_called_once_with(
            UserId(USER_ID), IntegrationPrimaryChanged(integration_id="gmail", account_count=2)
        )

    async def test_renaming_a_secondary_account_keeps_the_primary(self, seams: Seams) -> None:
        seams.get_record.return_value = _record(
            make_integration_account("ca_1"), make_integration_account("ca_2"), primary="ca_2"
        )

        result = await update_account(
            USER_ID, "gmail", "ca_1", nickname="  Work  ", rename=True, make_primary=False
        )

        seams.name.assert_awaited_once_with(USER_ID, "gmail", "ca_1", "Work")
        assert [(a.id, a.nickname) for a in result.accounts] == [
            ("ca_1", "Work"),
            ("ca_2", None),
        ]
        assert result.primary_account_id == "ca_2"
        assert seams.get_record.await_args_list == [call(USER_ID, "gmail")] * 2
        seams.workflow_triggers.assert_not_awaited()
        seams.capture.assert_called_once_with(
            UserId(USER_ID), IntegrationAccountRenamed(integration_id="gmail", cleared=False)
        )

    async def test_an_account_removed_mid_rename_is_404(self, seams: Seams) -> None:
        seams.get_record.return_value = _record(make_integration_account("ca_1"))
        seams.name.side_effect = None
        seams.name.return_value = None

        with pytest.raises(AppError) as exc:
            await update_account(
                USER_ID, "gmail", "ca_1", nickname="Work", rename=True, make_primary=False
            )

        assert exc.value == AppError(
            message="Account not found on this integration",
            status_code=404,
            meta={"integration_id": "gmail", "account": "ca_1"},
        )
        seams.capture.assert_not_called()

    async def test_a_blank_name_clears_the_nickname(self, seams: Seams) -> None:
        seams.get_record.return_value = _record(
            make_integration_account("ca_1", nickname="Work"), make_integration_account("ca_2")
        )

        result = await update_account(
            USER_ID, "gmail", "ca_1", nickname="   ", rename=True, make_primary=False
        )

        assert result.accounts[0].nickname is None
        seams.capture.assert_called_once_with(
            UserId(USER_ID), IntegrationAccountRenamed(integration_id="gmail", cleared=True)
        )


class TestRemoveAccount:
    async def test_removing_a_secondary_account_keeps_the_primary_and_its_triggers(
        self, seams: Seams
    ) -> None:
        seams.get_record.return_value = _record(
            make_integration_account("ca_1"),
            make_integration_account("ca_2"),
            make_integration_account("ca_3"),
            primary="ca_3",
        )

        result = await remove_account(USER_ID, "gmail", "ca_1")

        assert result is not None
        assert [a.id for a in result.accounts] == ["ca_2", "ca_3"]
        assert result.primary_account_id == "ca_3"
        seams.get_record.assert_awaited_once_with(USER_ID, "gmail")
        # GAIA names the account; Composio revokes its own id for it.
        seams.composio.delete_connected_account.assert_awaited_once_with(
            provider_account_id("ca_1")
        )
        seams.workflow_triggers.assert_not_awaited()
        seams.subscriptions.assert_not_awaited()
        seams.capture.assert_called_once_with(
            UserId(USER_ID), IntegrationAccountRemoved(integration_id="gmail", account_count=2)
        )

    @pytest.mark.regression
    async def test_a_revoke_that_raises_captures_nothing(self, seams: Seams) -> None:
        """Regression: the removal was captured before Composio revoked the account."""
        seams.get_record.return_value = _record(
            make_integration_account("ca_1"), make_integration_account("ca_2")
        )
        seams.composio.delete_connected_account.side_effect = RuntimeError("composio down")

        with pytest.raises(RuntimeError, match="composio down"):
            await remove_account(USER_ID, "gmail", "ca_1")

        seams.save.assert_not_awaited()
        seams.capture.assert_not_called()

    @pytest.mark.regression
    async def test_a_last_account_disconnect_that_raises_captures_nothing(
        self, seams: Seams
    ) -> None:
        seams.get_record.return_value = _record(make_integration_account("ca_1"))
        seams.disconnect.side_effect = RuntimeError("composio down")

        with pytest.raises(RuntimeError, match="composio down"):
            await remove_account(USER_ID, "gmail", "ca_1")

        seams.capture.assert_not_called()

    async def test_removing_the_primary_hands_it_on_and_moves_the_triggers(
        self, seams: Seams
    ) -> None:
        seams.get_record.return_value = _record(
            make_integration_account("ca_1"), make_integration_account("ca_2")
        )

        result = await remove_account(USER_ID, "gmail", "ca_1")

        assert result is not None
        assert result.primary_account_id == "ca_2"
        _assert_triggers_resynced(seams)

    async def test_removing_the_last_account_disconnects_the_integration(
        self, seams: Seams
    ) -> None:
        seams.get_record.return_value = _record(make_integration_account("ca_1"))

        result = await remove_account(USER_ID, "gmail", "ca_1")

        assert result is None
        seams.disconnect.assert_awaited_once_with(USER_ID, "gmail")
        seams.save.assert_not_awaited()
        seams.capture.assert_called_once_with(
            UserId(USER_ID), IntegrationAccountRemoved(integration_id="gmail", account_count=0)
        )


class TestReconnectingAnAccount:
    """Two callbacks for one reconnect: the conditional transition picks the one publisher."""

    @staticmethod
    def _restore_updates(**extra: object) -> dict[str, object]:
        return {
            **extra,
            "status": IntegrationStatus.CONNECTED,
            "expired_at": None,
            "expired_reason": None,
        }

    async def test_the_callback_that_loses_the_restore_race_reports_already_connected(
        self, seams: Seams
    ) -> None:
        expired = make_integration_account("ca_1", status=IntegrationStatus.EXPIRED)
        stale = _record(expired, primary="ca_1", status=IntegrationStatus.EXPIRED)
        restored = expired.model_copy(update={"status": IntegrationStatus.CONNECTED})
        saved = _record(restored, primary="ca_1")
        seams.get_record.side_effect = [stale, stale, saved]

        with (
            patch(f"{LIFECYCLE}.fetch_account_identity", AsyncMock(return_value={})),
            patch(
                f"{LIFECYCLE}.transition_account", AsyncMock(side_effect=[saved, None])
            ) as transition,
        ):
            first = await record_connected_account(
                USER_ID, composio_integration("gmail"), expired.connected_account_id
            )
            second = await record_connected_account(
                USER_ID, composio_integration("gmail"), expired.connected_account_id
            )

        assert first == AccountConnected(
            account=restored,
            primary_changed=False,
            outcome=AccountConnectOutcome.RECONNECTED,
            primary_restored=True,
        )
        assert second == AccountConnected(
            account=restored,
            primary_changed=False,
            outcome=AccountConnectOutcome.ALREADY_CONNECTED,
            primary_restored=False,
        )
        expected_call = call(
            USER_ID,
            "gmail",
            "ca_1",
            guard={"status": {"$ne": IntegrationStatus.CONNECTED}},
            updates=self._restore_updates(),
        )
        assert transition.await_args_list == [expected_call, expected_call]
        assert seams.get_record.await_args_list == [call(USER_ID, "gmail")] * 3

    async def test_a_restore_with_a_new_identity_relabels_the_account(self, seams: Seams) -> None:
        expired = make_integration_account(
            "ca_1", status=IntegrationStatus.EXPIRED, identity={"email": "old@acme.com"}
        )
        stale = _record(expired, primary="ca_1", status=IntegrationStatus.EXPIRED)
        identity = {"email": "new@acme.com"}
        relabelled = expired.model_copy(
            update={
                "identity": identity,
                "label": "new@acme.com",
                "nickname": None,
                "status": IntegrationStatus.CONNECTED,
            }
        )
        saved = _record(relabelled, primary="ca_1")
        seams.get_record.return_value = stale

        with (
            patch(f"{LIFECYCLE}.fetch_account_identity", AsyncMock(return_value=dict(identity))),
            patch(f"{LIFECYCLE}.transition_account", AsyncMock(return_value=saved)) as transition,
        ):
            result = await record_connected_account(
                USER_ID, composio_integration("gmail"), expired.connected_account_id
            )

        assert result == AccountConnected(
            account=relabelled,
            primary_changed=False,
            outcome=AccountConnectOutcome.RECONNECTED,
            primary_restored=True,
        )
        transition.assert_awaited_once_with(
            USER_ID,
            "gmail",
            "ca_1",
            guard={"status": {"$ne": IntegrationStatus.CONNECTED}},
            updates=self._restore_updates(identity=identity, label="new@acme.com", nickname=None),
        )

    async def test_a_restore_whose_account_vanished_fails_naming_it(self, seams: Seams) -> None:
        expired = make_integration_account("ca_1", status=IntegrationStatus.EXPIRED)
        stale = _record(expired, primary="ca_1", status=IntegrationStatus.EXPIRED)
        seams.get_record.side_effect = [stale, _record(primary=None)]

        with (
            patch(f"{LIFECYCLE}.fetch_account_identity", AsyncMock(return_value={})),
            patch(f"{LIFECYCLE}.transition_account", AsyncMock(return_value=None)),
        ):
            with pytest.raises(LookupError, match="ca_1"):
                await record_connected_account(
                    USER_ID, composio_integration("gmail"), expired.connected_account_id
                )

    async def test_a_sign_in_as_an_existing_account_retires_the_expired_one(
        self, seams: Seams
    ) -> None:
        identity = {"email": "ada@acme.com"}
        expired = make_integration_account(
            "ca_1", status=IntegrationStatus.EXPIRED, identity={"email": "old@acme.com"}
        )
        twin = make_integration_account("ca_2", identity=identity)
        seams.get_record.return_value = _record(expired, twin, primary="ca_1")

        with (
            patch(f"{LIFECYCLE}.fetch_account_identity", AsyncMock(return_value=dict(identity))),
            patch(f"{LIFECYCLE}.transition_account", AsyncMock()) as transition,
            patch(f"{LIFECYCLE}.remove_account", AsyncMock()) as remove,
        ):
            result = await record_connected_account(
                USER_ID, composio_integration("gmail"), expired.connected_account_id
            )

        assert result == AccountConnected(
            account=twin,
            primary_changed=True,
            outcome=AccountConnectOutcome.ALREADY_CONNECTED,
            primary_restored=False,
        )
        remove.assert_awaited_once_with(USER_ID, "gmail", "ca_1")
        transition.assert_not_awaited()

    async def test_a_provider_swap_deletes_the_old_grant_once(self, seams: Seams) -> None:
        identity = {"email": "ada@acme.com"}
        expired = make_integration_account(
            "ca_1", status=IntegrationStatus.EXPIRED, identity=identity
        )
        stale = _record(expired, primary="ca_1", status=IntegrationStatus.EXPIRED)
        swapped_acct = expired.model_copy(
            update={
                "connected_account_id": "ca_new_provider",
                "status": IntegrationStatus.CONNECTED,
            }
        )
        saved = _record(swapped_acct, primary="ca_1")
        seams.get_record.side_effect = [stale, saved]

        with (
            patch(f"{LIFECYCLE}.fetch_account_identity", AsyncMock(return_value=dict(identity))),
            patch(f"{LIFECYCLE}.transition_account", AsyncMock(return_value=saved)) as transition,
        ):
            first = await record_connected_account(
                USER_ID, composio_integration("gmail"), "ca_new_provider"
            )
            second = await record_connected_account(
                USER_ID, composio_integration("gmail"), "ca_new_provider"
            )

        assert first == AccountConnected(
            account=swapped_acct,
            primary_changed=False,
            outcome=AccountConnectOutcome.RECONNECTED,
            primary_restored=True,
        )
        # The repeat callback reads the swapped account and is a re-auth, not a publisher.
        assert second == AccountConnected(
            account=swapped_acct,
            primary_changed=False,
            outcome=AccountConnectOutcome.ALREADY_CONNECTED,
            primary_restored=False,
        )
        transition.assert_awaited_once_with(
            USER_ID,
            "gmail",
            "ca_1",
            guard={
                "connected_account_id": expired.connected_account_id,
                "status": {"$ne": IntegrationStatus.CONNECTED},
            },
            updates={
                "connected_account_id": "ca_new_provider",
                "identity": identity,
                "label": "ada@acme.com",
                "status": IntegrationStatus.CONNECTED,
                "expired_at": None,
                "expired_reason": None,
            },
        )
        seams.composio.delete_connected_account.assert_awaited_once_with(
            expired.connected_account_id
        )
        seams.capture.assert_called_once_with(
            UserId(USER_ID),
            IntegrationAccountAdded(
                integration_id="gmail", account_count=1, replaced=True, has_identity=True
            ),
        )

    async def test_a_swap_whose_account_vanished_fails_naming_it(self, seams: Seams) -> None:
        identity = {"email": "ada@acme.com"}
        expired = make_integration_account(
            "ca_1", status=IntegrationStatus.EXPIRED, identity=identity
        )
        seams.get_record.side_effect = [
            _record(expired, primary="ca_1", status=IntegrationStatus.EXPIRED),
            _record(primary=None),
        ]

        with (
            patch(f"{LIFECYCLE}.fetch_account_identity", AsyncMock(return_value=dict(identity))),
            patch(f"{LIFECYCLE}.transition_account", AsyncMock(return_value=None)),
        ):
            with pytest.raises(LookupError, match="ca_1"):
                await record_connected_account(
                    USER_ID, composio_integration("gmail"), "ca_new_provider"
                )

    async def test_a_swap_that_saved_without_the_account_fails_naming_it(
        self, seams: Seams
    ) -> None:
        identity = {"email": "ada@acme.com"}
        expired = make_integration_account(
            "ca_1", status=IntegrationStatus.EXPIRED, identity=identity
        )
        seams.get_record.return_value = _record(
            expired, primary="ca_1", status=IntegrationStatus.EXPIRED
        )

        with (
            patch(f"{LIFECYCLE}.fetch_account_identity", AsyncMock(return_value=dict(identity))),
            patch(
                f"{LIFECYCLE}.transition_account",
                AsyncMock(return_value=_record(primary=None)),
            ),
        ):
            with pytest.raises(LookupError, match="ca_1"):
                await record_connected_account(
                    USER_ID, composio_integration("gmail"), "ca_new_provider"
                )

    async def test_a_brand_new_account_is_added_as_added(self, seams: Seams) -> None:
        seams.get_record.return_value = None

        async def _append(user_id: str, integration_id: str, account: IntegrationAccount):
            return _record(account, primary=account.id)

        with (
            patch(
                f"{LIFECYCLE}.fetch_account_identity",
                AsyncMock(return_value={"email": "ada@acme.com"}),
            ),
            patch(
                f"{LIFECYCLE}.append_account_if_absent", AsyncMock(side_effect=_append)
            ) as append,
            patch(f"{LIFECYCLE}.transition_account", AsyncMock()) as transition,
        ):
            result = await record_connected_account(
                USER_ID, composio_integration("gmail"), "ca_brand_new"
            )

        assert isinstance(result, AccountConnected)
        assert result.outcome is AccountConnectOutcome.ADDED
        assert result.primary_changed is True
        assert result.primary_restored is False
        assert result.account.connected_account_id == "ca_brand_new"
        append.assert_awaited_once_with(USER_ID, "gmail", result.account)
        transition.assert_not_awaited()
        seams.capture.assert_called_once_with(
            UserId(USER_ID),
            IntegrationAccountAdded(
                integration_id="gmail", account_count=1, replaced=False, has_identity=True
            ),
        )

    async def test_a_swap_the_loser_of_the_race_reports_the_winners_connect(
        self, seams: Seams
    ) -> None:
        identity = {"email": "ada@acme.com"}
        expired = make_integration_account(
            "ca_1", status=IntegrationStatus.EXPIRED, identity=identity
        )
        stale = _record(expired, primary="ca_1", status=IntegrationStatus.EXPIRED)
        swapped_acct = expired.model_copy(
            update={
                "connected_account_id": "ca_new_provider",
                "status": IntegrationStatus.CONNECTED,
            }
        )
        saved = _record(swapped_acct, primary="ca_1")
        seams.get_record.side_effect = [stale, saved]

        with (
            patch(f"{LIFECYCLE}.fetch_account_identity", AsyncMock(return_value=dict(identity))),
            patch(
                f"{LIFECYCLE}.transition_account", AsyncMock(side_effect=[None, None])
            ) as transition,
        ):
            result = await record_connected_account(
                USER_ID, composio_integration("gmail"), "ca_new_provider"
            )

        assert result == AccountConnected(
            account=swapped_acct,
            primary_changed=False,
            outcome=AccountConnectOutcome.ALREADY_CONNECTED,
            primary_restored=False,
        )
        expected_updates = {
            "connected_account_id": "ca_new_provider",
            "identity": identity,
            "label": "ada@acme.com",
            "status": IntegrationStatus.CONNECTED,
            "expired_at": None,
            "expired_reason": None,
        }
        assert transition.await_args_list == [
            call(
                USER_ID,
                "gmail",
                "ca_1",
                guard={
                    "connected_account_id": expired.connected_account_id,
                    "status": {"$ne": IntegrationStatus.CONNECTED},
                },
                updates=expected_updates,
            ),
            call(
                USER_ID,
                "gmail",
                "ca_1",
                guard={
                    "connected_account_id": expired.connected_account_id,
                    "status": IntegrationStatus.CONNECTED,
                },
                updates=expected_updates,
            ),
        ]
        assert seams.get_record.await_args_list == [call(USER_ID, "gmail")] * 2
        seams.composio.delete_connected_account.assert_not_awaited()
        seams.capture.assert_not_called()

    async def test_a_restore_saved_without_the_account_fails_naming_it(self, seams: Seams) -> None:
        expired = make_integration_account("ca_1", status=IntegrationStatus.EXPIRED)
        seams.get_record.return_value = _record(
            expired, primary="ca_1", status=IntegrationStatus.EXPIRED
        )

        with (
            patch(f"{LIFECYCLE}.fetch_account_identity", AsyncMock(return_value={})),
            patch(
                f"{LIFECYCLE}.transition_account",
                AsyncMock(return_value=_record(primary=None)),
            ),
        ):
            with pytest.raises(LookupError, match="ca_1"):
                await record_connected_account(
                    USER_ID, composio_integration("gmail"), expired.connected_account_id
                )

    async def test_a_swap_that_recovers_an_account_expired_after_the_read_is_reconnected(
        self, seams: Seams
    ) -> None:
        """The read saw CONNECTED, but the write saw the expiry: the write's status decides."""
        identity = {"email": "ada@acme.com"}
        live = make_integration_account("ca_1", identity=identity)
        stale = _record(live, primary="ca_1")
        swapped_acct = live.model_copy(
            update={
                "connected_account_id": "ca_new_provider",
                "status": IntegrationStatus.CONNECTED,
            }
        )
        saved = _record(swapped_acct, primary="ca_1")
        seams.get_record.return_value = stale

        with (
            patch(f"{LIFECYCLE}.fetch_account_identity", AsyncMock(return_value=dict(identity))),
            patch(f"{LIFECYCLE}.transition_account", AsyncMock(return_value=saved)) as transition,
        ):
            result = await record_connected_account(
                USER_ID, composio_integration("gmail"), "ca_new_provider"
            )

        assert result == AccountConnected(
            account=swapped_acct,
            primary_changed=False,
            outcome=AccountConnectOutcome.RECONNECTED,
            primary_restored=True,
        )
        assert transition.await_args.kwargs["guard"]["status"] == {
            "$ne": IntegrationStatus.CONNECTED
        }

    async def test_a_swap_of_a_still_connected_account_is_already_connected(
        self, seams: Seams
    ) -> None:
        identity = {"email": "ada@acme.com"}
        live = make_integration_account("ca_1", identity=identity)
        stale = _record(live, primary="ca_1")
        swapped_acct = live.model_copy(update={"connected_account_id": "ca_new_provider"})
        saved = _record(swapped_acct, primary="ca_1")
        seams.get_record.return_value = stale

        with (
            patch(f"{LIFECYCLE}.fetch_account_identity", AsyncMock(return_value=dict(identity))),
            patch(
                f"{LIFECYCLE}.transition_account", AsyncMock(side_effect=[None, saved])
            ) as transition,
        ):
            result = await record_connected_account(
                USER_ID, composio_integration("gmail"), "ca_new_provider"
            )

        assert result == AccountConnected(
            account=swapped_acct,
            primary_changed=False,
            outcome=AccountConnectOutcome.ALREADY_CONNECTED,
            primary_restored=True,
        )
        assert transition.await_count == 2
        seams.composio.delete_connected_account.assert_awaited_once_with(live.connected_account_id)

    async def test_a_failed_old_grant_cleanup_still_delivers_the_reconnect(
        self, seams: Seams
    ) -> None:
        identity = {"email": "ada@acme.com"}
        expired = make_integration_account(
            "ca_1", status=IntegrationStatus.EXPIRED, identity=identity
        )
        stale = _record(expired, primary="ca_1", status=IntegrationStatus.EXPIRED)
        swapped_acct = expired.model_copy(
            update={
                "connected_account_id": "ca_new_provider",
                "status": IntegrationStatus.CONNECTED,
            }
        )
        saved = _record(swapped_acct, primary="ca_1")
        seams.get_record.return_value = stale
        seams.composio.delete_connected_account.side_effect = RuntimeError("composio down")

        with (
            patch(f"{LIFECYCLE}.fetch_account_identity", AsyncMock(return_value=dict(identity))),
            patch(f"{LIFECYCLE}.transition_account", AsyncMock(return_value=saved)),
        ):
            result = await record_connected_account(
                USER_ID, composio_integration("gmail"), "ca_new_provider"
            )

        assert isinstance(result, AccountConnected)
        assert result.outcome is AccountConnectOutcome.RECONNECTED
        seams.capture.assert_called_once_with(
            UserId(USER_ID),
            IntegrationAccountAdded(
                integration_id="gmail", account_count=1, replaced=True, has_identity=True
            ),
        )

    async def test_the_loser_of_a_first_connect_race_reports_the_winners_account(
        self, seams: Seams
    ) -> None:
        seams.get_record.return_value = None
        winner = make_integration_account("ca_winner")
        winner = winner.model_copy(update={"connected_account_id": "ca_brand_new"})

        with (
            patch(
                f"{LIFECYCLE}.fetch_account_identity",
                AsyncMock(return_value={"email": "ada@acme.com"}),
            ),
            patch(
                f"{LIFECYCLE}.append_account_if_absent",
                AsyncMock(return_value=_record(winner, primary=winner.id)),
            ),
        ):
            result = await record_connected_account(
                USER_ID, composio_integration("gmail"), "ca_brand_new"
            )

        assert result == AccountConnected(
            account=winner,
            primary_changed=False,
            outcome=AccountConnectOutcome.ALREADY_CONNECTED,
            primary_restored=False,
        )
        seams.capture.assert_not_called()

    async def test_an_added_account_no_record_holds_fails_naming_it(self, seams: Seams) -> None:
        seams.get_record.return_value = None

        with (
            patch(
                f"{LIFECYCLE}.fetch_account_identity",
                AsyncMock(return_value={"email": "ada@acme.com"}),
            ),
            patch(
                f"{LIFECYCLE}.append_account_if_absent",
                AsyncMock(return_value=_record(primary=None)),
            ),
        ):
            with pytest.raises(LookupError, match="vanished while it was being added"):
                await record_connected_account(
                    USER_ID, composio_integration("gmail"), "ca_brand_new"
                )

    async def test_adding_a_second_account_keeps_the_existing_primary(self, seams: Seams) -> None:
        existing = make_integration_account("ca_1")
        seams.get_record.return_value = _record(existing, primary="ca_1")

        async def _append(user_id: str, integration_id: str, account: IntegrationAccount):
            return _record(existing, account, primary="ca_1")

        with (
            patch(
                f"{LIFECYCLE}.fetch_account_identity",
                AsyncMock(return_value={"email": "new@acme.com"}),
            ),
            patch(f"{LIFECYCLE}.append_account_if_absent", AsyncMock(side_effect=_append)),
        ):
            result = await record_connected_account(
                USER_ID, composio_integration("gmail"), "ca_brand_new"
            )

        assert isinstance(result, AccountConnected)
        assert result.outcome is AccountConnectOutcome.ADDED
        assert result.primary_changed is False
        assert result.account.connected_account_id == "ca_brand_new"
