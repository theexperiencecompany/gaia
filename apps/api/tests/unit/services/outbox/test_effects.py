"""The outbox effects: each runs its stored payload through the real handler."""

from collections.abc import Iterator
from contextlib import nullcontext
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import get_args
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from app.config.deployment import DeploymentKind, baseline_profile
from app.constants.email import EmailKind
from app.constants.outbox import OutboxEffect
from app.db.timeline_rules import NotRecorded
from app.models.email_models import EmailMessage
from app.models.outbox_models import (
    AccountDeletionEmail,
    OutboundEmail,
    ProviderAccountRevoke,
    UserEmail,
)
from app.services.outbox.effects import EFFECTS, _effect
from shared.py.analytics import Dedupe, UserId
from shared.py.analytics.catalog.platform_emails import PlatformEmailKind, PlatformEmailSent
from tests.helpers import last_await

EFFECTS_MODULE = "app.services.outbox.effects"
USER_ID = "507f1f77bcf86cd799439011"
WELCOME = {"user_id": USER_ID, "dodo_subscription_id": "sub_1"}


@pytest.fixture
def users() -> Iterator[MagicMock]:
    with patch(f"{EFFECTS_MODULE}.user_repository") as repository:
        repository.get = AsyncMock(
            return_value=SimpleNamespace(name="Alice Smith", email="alice@example.com")
        )
        yield repository


@pytest.fixture
def send_email() -> Iterator[AsyncMock]:
    with patch(f"{EFFECTS_MODULE}.send_pro_subscription_email", new_callable=AsyncMock) as send:
        yield send


@pytest.mark.unit
class TestTheWelcomeEmail:
    async def test_mails_the_subscriber_once_per_subscription(
        self, users: MagicMock, send_email: AsyncMock
    ) -> None:
        await EFFECTS[OutboxEffect.SUBSCRIPTION_WELCOME_EMAIL].run(WELCOME)

        users.get.assert_awaited_once_with(USER_ID)
        send_email.assert_awaited_once_with(
            user_name="Alice",
            user_email="alice@example.com",
            user_id=USER_ID,
            idempotency_key="pro-subscription-email:sub_1",
        )

    async def test_a_user_without_an_email_is_never_mailed(
        self, users: MagicMock, send_email: AsyncMock
    ) -> None:
        users.get = AsyncMock(return_value=SimpleNamespace(name="Alice Smith", email=None))

        await EFFECTS[OutboxEffect.SUBSCRIPTION_WELCOME_EMAIL].run(WELCOME)

        send_email.assert_not_awaited()

    async def test_a_user_with_no_first_name_is_greeted_generically(
        self, users: MagicMock, send_email: AsyncMock
    ) -> None:
        users.get = AsyncMock(return_value=SimpleNamespace(name=None, email="a@example.com"))

        await EFFECTS[OutboxEffect.SUBSCRIPTION_WELCOME_EMAIL].run(WELCOME)

        assert last_await(send_email).kwargs["user_name"] == "User"

    async def test_a_mail_failure_raises_for_the_drain_to_retry(
        self, users: MagicMock, send_email: AsyncMock
    ) -> None:
        send_email.side_effect = RuntimeError("provider down")

        with pytest.raises(RuntimeError, match="provider down"):
            await EFFECTS[OutboxEffect.SUBSCRIPTION_WELCOME_EMAIL].run(WELCOME)

    async def test_a_payload_that_does_not_match_its_effect_is_refused(
        self, users: MagicMock, send_email: AsyncMock
    ) -> None:
        with pytest.raises(ValueError, match="subscription_id"):
            await EFFECTS[OutboxEffect.SUBSCRIPTION_WELCOME_EMAIL].run({"user_id": USER_ID})

        send_email.assert_not_awaited()

    async def test_a_welcome_owed_before_apple_was_a_seller_is_still_sent(
        self, users: MagicMock, send_email: AsyncMock
    ) -> None:
        """A row written by the previous release waits in the outbox across a deploy."""
        users.get.return_value = MagicMock(email="payer@example.com", name="P")

        await EFFECTS[OutboxEffect.SUBSCRIPTION_WELCOME_EMAIL].run(
            {"user_id": USER_ID, "dodo_subscription_id": "sub_1"}
        )

        send_email.assert_awaited_once()


async def test_an_effect_is_paired_with_a_run_fed_the_stored_payload_validated_into_its_model() -> (
    None
):
    run = AsyncMock()

    effect, paired = _effect(ProviderAccountRevoke, run, NotRecorded("a test effect"))
    await paired.run({"connected_account_id": "ca_1"})

    assert effect is OutboxEffect.PROVIDER_ACCOUNT_REVOKE
    run.assert_awaited_once_with(ProviderAccountRevoke(connected_account_id="ca_1"))


@pytest.mark.unit
async def test_an_owed_email_reaches_the_provider_as_it_was_written() -> None:
    message = EmailMessage(
        sender="GAIA <brief@heygaia.io>",
        to=["a@example.com"],
        subject="Hello",
        html="<p>hi</p>",
        headers={"List-Unsubscribe": "<https://x>"},
    )
    stored = OutboundEmail(message=message).model_dump(mode="json")

    with (
        patch(f"{EFFECTS_MODULE}.get_email_provider") as provider,
        patch(f"{EFFECTS_MODULE}.settings", deployment=SimpleNamespace(emails_anyone=True)),
        patch(f"{EFFECTS_MODULE}.capture") as captured,
    ):
        provider.return_value.send = AsyncMock()
        await EFFECTS[OutboxEffect.EMAIL].run(stored)

    provider.return_value.send.assert_awaited_once_with(message)
    captured.assert_not_called()


@pytest.mark.unit
@pytest.mark.parametrize("taken", [True, False, RuntimeError("busy")])
async def test_an_email_to_a_user_is_counted_only_when_the_provider_took_it(
    taken: bool | RuntimeError,
) -> None:
    owed_at = datetime(2026, 12, 25, 9, tzinfo=UTC)
    email = OutboundEmail(
        message=EmailMessage(
            sender="s", to=["a@gmail.com"], subject="t", html="h", idempotency_key="k-1"
        ),
        about=UserEmail(
            user_id=USER_ID, kind=EmailKind.GETTING_STARTED, step="first_win", owed_at=owed_at
        ),
    )

    with (
        patch(f"{EFFECTS_MODULE}.get_email_provider") as provider,
        patch(f"{EFFECTS_MODULE}.settings", deployment=SimpleNamespace(emails_anyone=True)),
        patch(f"{EFFECTS_MODULE}.capture") as captured,
    ):
        provider.return_value.send = AsyncMock(side_effect=[taken])
        failed = isinstance(taken, RuntimeError)
        with pytest.raises(RuntimeError, match="busy") if failed else nullcontext():
            await EFFECTS[OutboxEffect.EMAIL].run(email.model_dump(mode="json"))

    assert captured.call_args_list == (
        [
            call(
                UserId(USER_ID),
                PlatformEmailSent(kind="getting_started", step="first_win"),
                Dedupe(key="k-1", occurred_at=owed_at),
            )
        ]
        if taken is True
        else []
    )


def test_the_event_names_every_kind_of_email() -> None:
    assert set(get_args(PlatformEmailKind)) == {kind.value for kind in EmailKind}


@pytest.mark.unit
@pytest.mark.parametrize(
    ("to", "sent"),
    [
        (["me@gmail.com"], True),
        (["me@gmail.com", "colleague@gmail.com"], True),
        (["stranger@gmail.com"], False),
        (["me@gmail.com", "stranger@gmail.com"], False),
    ],
)
async def test_a_development_instance_emails_only_the_addresses_it_was_given(
    to: list[str], sent: bool
) -> None:
    """Regression: test runs holding the real key mailed 173 made-up people in December 2026."""
    message = EmailMessage(sender="s", to=to, subject="Hello", html="<p>hi</p>")
    development = SimpleNamespace(
        deployment=baseline_profile(DeploymentKind.DEVELOPMENT),
        EMAIL_TEST_RECIPIENTS=frozenset({"me@gmail.com", "colleague@gmail.com"}),
    )

    with (
        patch(f"{EFFECTS_MODULE}.get_email_provider") as provider,
        patch(f"{EFFECTS_MODULE}.settings", development),
    ):
        provider.return_value.send = AsyncMock()
        await EFFECTS[OutboxEffect.EMAIL].run(
            OutboundEmail(message=message).model_dump(mode="json")
        )

    assert provider.return_value.send.await_count == int(sent)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("kind", "stands", "sent"),
    [
        (DeploymentKind.PRODUCTION, True, 1),
        (DeploymentKind.PRODUCTION, False, 0),
        (DeploymentKind.DEVELOPMENT, True, 0),
    ],
)
async def test_only_a_real_account_still_to_be_erased_is_told_so(
    kind: DeploymentKind, stands: bool, sent: int
) -> None:
    asked = datetime(2026, 12, 25, 9, tzinfo=UTC)
    message = EmailMessage(sender="s@heygaia.io", to=["a@example.com"], subject="Bye", html="h")
    owed = AccountDeletionEmail(user_id=USER_ID, requested_at=asked, message=message)

    with (
        patch(f"{EFFECTS_MODULE}.get_email_provider") as provider,
        patch(f"{EFFECTS_MODULE}.account_deletion_repository") as deletions,
        patch(
            f"{EFFECTS_MODULE}.settings",
            deployment=baseline_profile(kind),
            EMAIL_TEST_RECIPIENTS=frozenset(),
        ),
        patch(f"{EFFECTS_MODULE}.capture") as captured,
    ):
        provider.return_value.send = AsyncMock()
        deletions.is_request = AsyncMock(return_value=stands)
        await EFFECTS[OutboxEffect.ACCOUNT_DELETION_EMAIL].run(owed.model_dump(mode="json"))

    deletions.is_request.assert_awaited_once_with(USER_ID, asked)
    assert provider.return_value.send.await_args_list == [call(message)] * sent
    counted = call(
        UserId(USER_ID),
        PlatformEmailSent(kind="account"),
        Dedupe(key=message.idempotency_key, occurred_at=asked),
    )
    assert captured.call_args_list == [counted] * sent
