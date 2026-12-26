"""What a deletion ends at once: each task on its own row, and nothing once the request was taken back."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.email import CONTACT_EMAIL
from app.constants.integrations import IntegrationStatus
from app.constants.outbox import OutboxEffect
from app.models.integration_models import UserIntegrationDocument
from app.models.outbox_models import (
    AccountDeletionEmail,
    AccountDeletionTask,
    AccountDeletionWork,
)
from app.models.payment_models import SubscriptionDocument, SubscriptionStatus
from app.models.user_models import AccountDeletionState, UserDocument
from app.schemas.account_deletion import DeletionEnds
from app.services.account_deletion import effects, ends as ends_module
from app.services.email import senders
from app.services.integrations.integration_resolver import IntegrationResolver
from app.services.outbox.effects import EFFECTS
from tests.helpers import last_await

UID = "507f1f77bcf86cd799439011"
ASKED = datetime(2026, 12, 24, 9, tzinfo=UTC)
ERASED = datetime(2027, 1, 7, 9, tzinfo=UTC)

pytestmark = pytest.mark.unit


ENDS = DeletionEnds(subscription=True, apps=True)


async def _resolve(integration_id: str) -> SimpleNamespace | None:
    if integration_id == "since-retired":
        return None
    is_mcp = integration_id == "my-own-server"
    return SimpleNamespace(managed_by="mcp" if is_mcp else "composio")


@pytest.fixture
def seams() -> Iterator[SimpleNamespace]:
    user = UserDocument(
        id=UID,
        email="mira@example.com",
        name="Mira Rao",
        deletion=AccountDeletionState(erase_after=ERASED),
    )
    names = (
        "end_dodo_subscription",
        "disconnect_integration",
        "unlink_chat_accounts",
        "stop_conversation",
        "send_account_deletion_email",
    )
    stands = {name: AsyncMock() for name in names}
    mcp = SimpleNamespace(disconnect=AsyncMock())
    with (
        patch.multiple(effects, **stands),
        patch.object(effects, "get_email_provider") as provider,
        patch.object(effects.user_repository, "get", AsyncMock(return_value=user)) as owner,
        patch.object(
            effects.account_deletion_repository, "is_request", AsyncMock(return_value=True)
        ) as stands_still,
        patch.object(effects.device_token_repository, "delete_for_user", AsyncMock()) as tokens,
        patch.object(
            effects.conversation_repository,
            "working_ids_for_user",
            AsyncMock(return_value=["c1", "c2"]),
        ) as working,
        patch.object(ends_module.user_integration_repository, "list_for_user", AsyncMock()) as apps,
        patch.object(effects, "dodo_subscriptions", AsyncMock(return_value=[])) as subscriptions,
        patch.object(effects.payment_service, "stop_renewal", AsyncMock()) as stop_renewal,
        patch.object(effects, "deletion_ends", AsyncMock(return_value=ENDS)) as lost,
        patch.object(effects, "get_mcp_client", AsyncMock(return_value=mcp)) as client,
        patch.object(IntegrationResolver, "resolve", AsyncMock(side_effect=_resolve)),
    ):
        apps.return_value = [
            UserIntegrationDocument(user_id=UID, integration_id=app, status=status)
            for app, status in (
                ("gmail", IntegrationStatus.CONNECTED),
                ("slack", IntegrationStatus.EXPIRED),
                ("my-own-server", IntegrationStatus.CONNECTED),
                ("since-retired", IntegrationStatus.CONNECTED),
                ("added_never_connected", IntegrationStatus.CREATED),
            )
        ]
        provider.return_value.is_configured = AsyncMock(return_value=True)
        yield SimpleNamespace(
            **stands,
            is_request=stands_still,
            tokens=tokens,
            user=user,
            mcp=mcp,
            provider=provider,
            subscriptions=subscriptions,
            stop_renewal=stop_renewal,
            reads=(owner, working, apps, lost, client, subscriptions),
        )


def _subscription(status: SubscriptionStatus) -> SubscriptionDocument:
    return SubscriptionDocument(dodo_subscription_id=f"sub_{status}", user_id=UID, status=status)


async def _run(task: AccountDeletionTask) -> None:
    work = AccountDeletionWork(user_id=UID, requested_at=ASKED, task=task)
    await EFFECTS[OutboxEffect.ACCOUNT_DELETION](work.model_dump(mode="json"))


@pytest.mark.parametrize("task", list(AccountDeletionTask))
async def test_a_request_taken_back_ends_nothing(
    task: AccountDeletionTask, seams: SimpleNamespace
) -> None:
    seams.is_request.return_value = False

    await _run(task)

    seams.is_request.assert_awaited_once_with(UID, ASKED)
    for name in ("end_dodo_subscription", "disconnect_integration", "unlink_chat_accounts"):
        getattr(seams, name).assert_not_awaited()
    seams.stop_conversation.assert_not_awaited()
    seams.send_account_deletion_email.assert_not_awaited()
    seams.tokens.assert_not_awaited()


async def test_every_read_is_about_the_person_leaving(seams: SimpleNamespace) -> None:
    for task in AccountDeletionTask:
        await _run(task)
    for read in seams.reads:
        assert {call.args for call in read.await_args_list} == {(UID,)}


async def test_a_paid_period_runs_out_and_one_on_hold_ends_now(seams: SimpleNamespace) -> None:
    active, second, held = (
        _subscription(status)
        for status in (
            SubscriptionStatus.ACTIVE,
            SubscriptionStatus.ACTIVE,
            SubscriptionStatus.ON_HOLD,
        )
    )
    seams.subscriptions.return_value = [active, second, held]
    seams.stop_renewal.side_effect = [RuntimeError("dodo is down"), None]

    with pytest.raises(ExceptionGroup, match=r"^Dodo could still charge for a subscription"):
        await _run(AccountDeletionTask.END_SUBSCRIPTION)

    assert [call.args for call in seams.stop_renewal.await_args_list] == [(active,), (second,)]
    seams.end_dodo_subscription.assert_awaited_once_with(held)


async def test_one_app_that_will_not_disconnect_does_not_keep_the_others(
    seams: SimpleNamespace,
) -> None:
    seams.disconnect_integration.side_effect = [RuntimeError("composio down"), None]

    with pytest.raises(ExceptionGroup, match=r"^Some apps are still connected"):
        await _run(AccountDeletionTask.DISCONNECT_APPS)

    assert [call.args for call in seams.disconnect_integration.await_args_list] == [
        (UID, "gmail"),
        (UID, "slack"),
    ]
    # Only its access ends: disconnect_integration would delete the server they added.
    assert [call.args for call in seams.mcp.disconnect.await_args_list] == [
        ("my-own-server",),
        ("since-retired",),
    ]


async def test_no_phone_or_chat_app_can_be_messaged_any_more(seams: SimpleNamespace) -> None:
    await _run(AccountDeletionTask.UNLINK_CHATS)
    seams.tokens.assert_awaited_once_with(UID)
    seams.unlink_chat_accounts.assert_awaited_once_with(seams.user)


async def test_every_conversation_at_work_is_stopped(seams: SimpleNamespace) -> None:
    await _run(AccountDeletionTask.STOP_WORK)
    assert [call.args for call in seams.stop_conversation.await_args_list] == [
        ("c1", UID),
        ("c2", UID),
    ]


async def test_the_owner_is_told_the_date_once_per_request(seams: SimpleNamespace) -> None:
    await _run(AccountDeletionTask.TELL_OWNER)
    seams.send_account_deletion_email.assert_awaited_once_with(
        user_name="Mira",
        user_email="mira@example.com",
        erase_after=ERASED,
        user_id=UID,
        requested_at=ASKED,
        ends=ENDS,
    )


async def test_a_hosted_server_that_cannot_mail_fails_loud(seams: SimpleNamespace) -> None:
    seams.provider.return_value.is_configured.return_value = False
    with pytest.raises(
        RuntimeError, match=r"^No email provider is set up, so the owner was not told$"
    ):
        await _run(AccountDeletionTask.TELL_OWNER)


async def test_a_self_hosted_server_that_cannot_mail_leaves_it_to_the_app(
    seams: SimpleNamespace,
) -> None:
    seams.provider.return_value.is_configured.return_value = False
    deployment = SimpleNamespace(enforces_plans=False)
    with patch.object(effects, "settings", SimpleNamespace(deployment=deployment)):
        await _run(AccountDeletionTask.TELL_OWNER)
    seams.send_account_deletion_email.assert_not_awaited()


async def test_what_the_last_release_owed_the_marketing_list_settles_quietly(
    seams: SimpleNamespace,
) -> None:
    await _run(AccountDeletionTask.LEAVE_MARKETING)
    await EFFECTS[OutboxEffect.MARKETING_CONTACT_REMOVAL]({"user_id": UID})
    for ended in (
        seams.end_dodo_subscription,
        seams.disconnect_integration,
        seams.mcp.disconnect,
        seams.unlink_chat_accounts,
        seams.stop_conversation,
        seams.send_account_deletion_email,
    ):
        ended.assert_not_awaited()


@pytest.mark.parametrize(
    ("ends", "named"),
    [
        (DeletionEnds(subscription=False, apps=False), set()),
        (DeletionEnds(subscription=True, apps=False), {"subscribe again"}),
        (DeletionEnds(subscription=False, apps=True), {"reconnect your apps"}),
        (
            DeletionEnds(
                subscription=True, pro_until=datetime(2027, 1, 20, 9, tzinfo=UTC), apps=True
            ),
            {"have Pro until <strong>January 20, 2027</strong>", "reconnect your apps"},
        ),
        (DeletionEnds(subscription=True, apps=True), {"subscribe again", "reconnect your apps"}),
        (
            DeletionEnds(subscription=False, apps=False, apple_subscription=True),
            {"Your Apple subscription keeps charging"},
        ),
    ],
)
async def test_the_email_names_the_date_and_only_what_the_person_loses(
    ends: DeletionEnds, named: set[str]
) -> None:
    with patch.object(senders, "send_email", AsyncMock()) as send:
        await senders.send_account_deletion_email(
            user_name="Mira",
            user_email="mira@example.com",
            user_id=UID,
            requested_at=ASKED,
            erase_after=ERASED,
            ends=ends,
        )

    message = last_await(send).args[0]
    assert message.to == ["mira@example.com"]
    assert message.idempotency_key == f"account-deletion:{UID}:{ASKED.isoformat()}"
    assert last_await(send).kwargs["user_id"] == UID
    assert last_await(send).kwargs["owed_as"](message) == AccountDeletionEmail(
        user_id=UID, requested_at=ASKED, message=message
    )
    assert message.subject == "Your GAIA account will be deleted"
    assert message.reply_to == CONTACT_EMAIL
    assert "January 7, 2027" in message.html
    assert "Mira" in message.html
    assert re.search(r">\s*Sign in to restore it\s*<", message.html)
    words = " ".join(message.html.split())
    losses = (
        "have Pro until <strong>January 20, 2027</strong>",
        "subscribe again",
        "reconnect your apps",
        "Your Apple subscription keeps charging",
    )
    assert {loss for loss in losses if loss in words} == named
    assert "/login" in message.html
