"""Stopping all emails reaches the Resend marketing list too, and survives Resend being down."""

from unittest.mock import AsyncMock, call, patch

import pytest
from resend.exceptions import ResendError

from app.constants.email import EmailTopic
from app.constants.outbox import OutboxEffect
from app.models.outbox_models import MarketingContactRemoval, Owed
from app.models.user_models import UserDocument
from app.services.email.providers.resend_provider import ResendEmailProvider
from app.services.notification.opt_out import set_email_topics, stop_email
from app.services.outbox.effects import EFFECTS

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
EMAIL = "priya@example.com"
_OPT_OUT = "app.services.notification.opt_out"
_PROVIDER = "app.services.email.providers.resend_provider"


def _user() -> UserDocument:
    return UserDocument(id=USER_ID, email=EMAIL)


async def test_stopping_all_turns_the_channel_off_and_owes_the_removal() -> None:
    with (
        patch(f"{_OPT_OUT}.user_repository") as users,
        patch(f"{_OPT_OUT}.outbox_repository") as outbox,
    ):
        users.get = AsyncMock(return_value=_user())
        users.set_channel_preferences = AsyncMock()
        outbox.add = AsyncMock()
        await stop_email(USER_ID, None)

    users.get.assert_awaited_once_with(USER_ID)
    users.set_channel_preferences.assert_awaited_once_with(USER_ID, {"email": False})
    assert outbox.add.await_args is not None
    [owed] = outbox.add.await_args.args[0]
    assert owed.payload == MarketingContactRemoval(user_id=USER_ID)
    assert owed.key == USER_ID
    assert outbox.add.await_args.kwargs == {"user_id": USER_ID}


async def test_stopping_one_topic_leaves_the_marketing_list_alone() -> None:
    with (
        patch(f"{_OPT_OUT}.user_repository") as users,
        patch(f"{_OPT_OUT}.outbox_repository") as outbox,
    ):
        users.set_email_topics = AsyncMock()
        outbox.add = AsyncMock()
        await stop_email(USER_ID, EmailTopic.TIPS)

    users.set_email_topics.assert_awaited_once_with(USER_ID, {EmailTopic.TIPS: False})
    outbox.add.assert_not_awaited()


@pytest.mark.parametrize(
    ("on", "found", "owed"), [(False, True, 1), (True, True, 0), (False, False, 0)]
)
async def test_only_turning_news_off_takes_someone_off_the_marketing_list(
    on: bool, found: bool, owed: int
) -> None:
    with (
        patch(f"{_OPT_OUT}.user_repository") as users,
        patch(f"{_OPT_OUT}.outbox_repository") as outbox,
    ):
        users.set_email_topics = AsyncMock()
        users.get = AsyncMock(return_value=_user() if found else None)
        outbox.add = AsyncMock()
        await set_email_topics(USER_ID, {EmailTopic.NEWS: on})

    users.set_email_topics.assert_awaited_once_with(USER_ID, {EmailTopic.NEWS: on})
    removal = call(
        [Owed(payload=MarketingContactRemoval(user_id=USER_ID), key=USER_ID)], user_id=USER_ID
    )
    assert outbox.add.await_args_list == [removal] * owed


async def test_a_deleted_account_owes_nothing() -> None:
    with (
        patch(f"{_OPT_OUT}.user_repository") as users,
        patch(f"{_OPT_OUT}.outbox_repository") as outbox,
    ):
        users.get = AsyncMock(return_value=None)
        outbox.add = AsyncMock()
        await stop_email(USER_ID, None)

    outbox.add.assert_not_awaited()


@pytest.mark.parametrize("found", [None, _user().model_copy(update={"email": ""})])
async def test_an_account_with_no_address_left_has_nothing_to_remove(
    found: UserDocument | None,
) -> None:
    with (
        patch("app.services.outbox.effects.user_repository.get", new=AsyncMock(return_value=found)),
        patch("app.services.outbox.effects.remove_marketing_contact") as remove,
    ):
        await EFFECTS[OutboxEffect.MARKETING_CONTACT_REMOVAL]({"user_id": USER_ID})

    remove.assert_not_called()


async def test_the_owed_effect_removes_the_users_address() -> None:
    with (
        patch(
            "app.services.outbox.effects.user_repository.get", new=AsyncMock(return_value=_user())
        ) as get,
        patch("app.services.email.senders.get_marketing_contacts") as contacts,
    ):
        contacts.return_value = ResendEmailProvider()
        with patch.object(ResendEmailProvider, "remove_contact", new_callable=AsyncMock) as remove:
            await EFFECTS[OutboxEffect.MARKETING_CONTACT_REMOVAL]({"user_id": USER_ID})

    remove.assert_awaited_once_with(EMAIL)
    get.assert_awaited_once_with(USER_ID)


@pytest.fixture
def resend_list():
    with (
        patch.object(ResendEmailProvider, "_apply_api_key", new_callable=AsyncMock),
        patch(f"{_PROVIDER}.settings") as settings,
        patch(f"{_PROVIDER}.resend.Contacts.remove") as remove,
    ):
        settings.RESEND_AUDIENCE_ID = "aud_1"
        yield remove


async def test_resend_is_told_to_drop_the_contact(resend_list) -> None:
    await ResendEmailProvider().remove_contact(EMAIL)

    resend_list.assert_called_once_with(audience_id="aud_1", email=EMAIL)


async def test_a_contact_already_gone_counts_as_removed(resend_list) -> None:
    resend_list.side_effect = ResendError(404, "not_found", "Contact not found", "")

    await ResendEmailProvider().remove_contact(EMAIL)


async def test_any_other_resend_failure_is_raised_so_the_outbox_retries(resend_list) -> None:
    resend_list.side_effect = ResendError(500, "application_error", "down", "")

    with pytest.raises(ResendError):
        await ResendEmailProvider().remove_contact(EMAIL)
