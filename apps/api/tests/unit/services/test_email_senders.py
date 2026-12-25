"""Unit tests for platform email senders (app/services/email).

Tests cover:
- Async email functions: send_welcome_email, add_marketing_contact, send_inactive_user_email
"""

from unittest.mock import AsyncMock, patch

import pytest

from app.constants.email import EmailKind, EmailTopic
from app.constants.log_tags import LogTag
from app.services.email import (
    add_marketing_contact,
    send_badge_earned_email,
    send_inactive_user_email,
    send_welcome_email,
)
from app.services.providers.provider_credentials_service import ProviderConfig
from tests.helpers import captured_wide_event, last_await

SENDER_USER_ID = "507f1f77bcf86cd799439011"

SENDERS = "app.services.email.senders"
RESEND_PROVIDER = "app.services.email.providers.resend_provider"

# ===========================================================================
# Async: send_welcome_email
# ===========================================================================


class TestSendWelcomeEmail:
    @patch(f"{SENDERS}.send_email")
    @patch(f"{SENDERS}.render_email_template", return_value="<h1>Welcome</h1>")
    async def test_success(self, mock_render, mock_send):
        await send_welcome_email("user@example.com", "Alice", user_id=SENDER_USER_ID)

        assert mock_render.call_args[0][0] == "welcome.html"
        assert mock_render.call_args[1]["user_name"] == "Alice"
        mock_send.assert_awaited_once()
        message = mock_send.call_args[0][0]
        assert message.to == ["user@example.com"]
        assert message.subject == "From the founder of GAIA, personally"
        assert message.html == "<h1>Welcome</h1>"

    @pytest.mark.regression
    @patch(f"{SENDERS}.send_email")
    @patch(f"{SENDERS}.render_email_template", return_value="<h1>Welcome</h1>")
    async def test_carries_a_per_user_idempotency_key(self, mock_render, mock_send):
        """A sweep re-run after an unstamped send reuses the key; a changed key would re-mail."""
        await send_welcome_email("user@example.com", "Alice", user_id=SENDER_USER_ID)

        assert mock_send.call_args[0][0].idempotency_key == f"welcome-email:{SENDER_USER_ID}"

    @patch(f"{SENDERS}.send_email", side_effect=RuntimeError("API error"))
    @patch(f"{SENDERS}.render_email_template", return_value="<h1>ok</h1>")
    async def test_propagates_send_exception(self, mock_render, mock_send):
        """The failure is recorded against the user ID — the field every dashboard groups by — and carries no email address."""
        async with captured_wide_event() as event:
            with pytest.raises(RuntimeError, match="API error"):
                await send_welcome_email("user@example.com", user_id=SENDER_USER_ID)

        assert event["errors"] == [
            {
                "msg": f"{LogTag.MAIL} Failed to send welcome email to",
                "user": {"id": SENDER_USER_ID},
                "error": "API error",
                "error_type": "RuntimeError",
            }
        ]

    @patch(f"{SENDERS}.send_email")
    @patch(f"{SENDERS}.render_email_template", return_value="<h1>Hi</h1>")
    async def test_no_name_passed_through(self, mock_render, mock_send):
        await send_welcome_email("user@example.com", user_id=SENDER_USER_ID)
        assert mock_render.call_args[1]["user_name"] is None


# ===========================================================================
# Async: add_marketing_contact
# ===========================================================================


class TestAddMarketingContact:
    # add_contact exits early when RESEND_AUDIENCE_ID is empty (not configured).
    # All tests must patch settings so the guard passes and the real logic runs.

    @pytest.fixture(autouse=True)
    def _stored_resend_key(self):
        """Bind the provider's credential-store seam.

        The key resolves through provider_credentials_service (Postgres) at send
        time, which no unit test may touch.
        """
        config = ProviderConfig(api_key="re-stored")
        with patch(f"{RESEND_PROVIDER}.resolve_resend_config", new=AsyncMock(return_value=config)):
            yield

    @patch(f"{RESEND_PROVIDER}.settings")
    @patch(f"{RESEND_PROVIDER}.resend.Contacts.create")
    async def test_with_full_name(self, mock_create, mock_settings):
        mock_settings.RESEND_AUDIENCE_ID = "aud-test"  # pragma: allowlist secret
        await add_marketing_contact("alice@example.com", "Alice Smith", user_id=SENDER_USER_ID)

        mock_create.assert_called_once()
        params = mock_create.call_args[0][0]
        assert params["email"] == "alice@example.com"
        assert params["first_name"] == "Alice"
        assert params["last_name"] == "Smith"
        assert params["unsubscribed"] is False

    @patch(f"{RESEND_PROVIDER}.settings")
    @patch(f"{RESEND_PROVIDER}.resend.Contacts.create")
    async def test_without_name(self, mock_create, mock_settings):
        mock_settings.RESEND_AUDIENCE_ID = "aud-test"  # pragma: allowlist secret
        await add_marketing_contact("bob@example.com", user_id=SENDER_USER_ID)

        params = mock_create.call_args[0][0]
        assert params["first_name"] == ""
        assert params["last_name"] == ""

    @patch(f"{RESEND_PROVIDER}.settings")
    @patch(f"{RESEND_PROVIDER}.resend.Contacts.create")
    async def test_single_word_name(self, mock_create, mock_settings):
        mock_settings.RESEND_AUDIENCE_ID = "aud-test"  # pragma: allowlist secret
        await add_marketing_contact("user@example.com", "Alice", user_id=SENDER_USER_ID)

        params = mock_create.call_args[0][0]
        assert params["first_name"] == "Alice"
        assert params["last_name"] == ""

    @patch(f"{RESEND_PROVIDER}.settings")
    @patch(f"{RESEND_PROVIDER}.resend.Contacts.create")
    async def test_three_word_name(self, mock_create, mock_settings):
        mock_settings.RESEND_AUDIENCE_ID = "aud-test"  # pragma: allowlist secret
        await add_marketing_contact("user@example.com", "Alice Marie Smith", user_id=SENDER_USER_ID)

        params = mock_create.call_args[0][0]
        assert params["first_name"] == "Alice"
        assert params["last_name"] == "Marie Smith"

    @patch(f"{RESEND_PROVIDER}.settings")
    @patch(
        f"{RESEND_PROVIDER}.resend.Contacts.create",
        side_effect=RuntimeError("network error"),
    )
    async def test_provider_failure_is_recorded_and_re_raised(self, mock_create, mock_settings):
        """A rejected contact must reach the caller — the worker's except branch logs it added/settled anyway — and stays queryable keyed on the user ID, never the email."""
        mock_settings.RESEND_AUDIENCE_ID = "aud-test"  # pragma: allowlist secret
        async with captured_wide_event() as event:
            with pytest.raises(RuntimeError, match="network error"):
                await add_marketing_contact("user@example.com", "Alice", user_id=SENDER_USER_ID)

        assert event["errors"] == [
            {
                "msg": f"{LogTag.MAIL} Failed to add marketing contact for",
                "user": {"id": SENDER_USER_ID},
                "error": "network error",
                "error_type": "RuntimeError",
            }
        ]

    @patch(f"{RESEND_PROVIDER}.settings")
    @patch(f"{RESEND_PROVIDER}.resend.Contacts.create")
    async def test_whitespace_name_trimmed(self, mock_create, mock_settings):
        mock_settings.RESEND_AUDIENCE_ID = "aud-test"  # pragma: allowlist secret
        await add_marketing_contact("user@example.com", "  Alice  ", user_id=SENDER_USER_ID)

        params = mock_create.call_args[0][0]
        assert params["first_name"] == "Alice"
        assert params["last_name"] == ""

    @patch(f"{RESEND_PROVIDER}.settings")
    @patch(f"{RESEND_PROVIDER}.resend.Contacts.create")
    async def test_empty_string_name(self, mock_create, mock_settings):
        """An empty string name is falsy, so first/last should be empty."""
        mock_settings.RESEND_AUDIENCE_ID = "aud-test"  # pragma: allowlist secret
        await add_marketing_contact("user@example.com", "", user_id=SENDER_USER_ID)

        params = mock_create.call_args[0][0]
        assert params["first_name"] == ""
        assert params["last_name"] == ""


# ===========================================================================
# Async: send_inactive_user_email
# ===========================================================================


class TestSendInactiveUserEmail:
    # Throttle policy lives in the check_inactive_users worker task, not here —
    # see tests/unit/workers/test_user_tasks.py.

    @patch(f"{SENDERS}.build_unsubscribe_url", return_value="https://unsub")
    @patch(f"{SENDERS}.send_email")
    @patch(f"{SENDERS}.render_email_template", return_value="<h1>Miss you</h1>")
    async def test_success(self, mock_render, mock_send, mock_unsub_url):
        await send_inactive_user_email("user@example.com", "user-123", "Alice")

        assert mock_render.call_args[0][0] == "inactive.html"
        assert mock_render.call_args[1]["user_name"] == "Alice"
        mock_send.assert_awaited_once()
        message = mock_send.call_args[0][0]
        assert message.to == ["user@example.com"]
        assert message.html == "<h1>Miss you</h1>"
        assert mock_render.call_args[1]["unsubscribe_url"] == "https://unsub"
        mock_unsub_url.assert_called_once_with("user-123", EmailTopic.TIPS)
        assert mock_send.await_args.kwargs == {"kind": EmailKind.WIN_BACK, "user_id": "user-123"}

    @patch(f"{SENDERS}.build_unsubscribe_url", return_value="https://unsub")
    @patch(f"{SENDERS}.send_email", side_effect=RuntimeError("send failed"))
    @patch(f"{SENDERS}.render_email_template", return_value="<h1>ok</h1>")
    async def test_propagates_exception(self, mock_render, mock_send, mock_unsub_url):
        """The failure is recorded against the user ID — the field every dashboard groups by — and carries no email address."""
        async with captured_wide_event() as event:
            with pytest.raises(RuntimeError, match="send failed"):
                await send_inactive_user_email("user@example.com", SENDER_USER_ID)

        assert event["errors"] == [
            {
                "msg": f"{LogTag.MAIL} Failed to send inactive user email to",
                "user": {"id": SENDER_USER_ID},
                "error": "send failed",
                "error_type": "RuntimeError",
            }
        ]


@pytest.mark.parametrize("left_on", [True, False])
async def test_a_badge_email_can_be_turned_off_and_says_whether_it_went(left_on: bool) -> None:
    """Regression: badge emails had no unsubscribe link and went to people who had opted out."""
    with (
        patch(f"{SENDERS}.build_unsubscribe_url", return_value="https://unsub.test/tips") as link,
        patch(f"{SENDERS}.send_email", new=AsyncMock(return_value=left_on)) as send,
    ):
        sent = await send_badge_earned_email("a@example.com", "Alice", SENDER_USER_ID, "gold", "1%")

    assert sent is left_on
    link.assert_called_once_with(SENDER_USER_ID, EmailTopic.TIPS)
    message = last_await(send).args[0]
    assert message.subject == "You're in the top 1% of GAIA users"
    assert 'href="https://unsub.test/tips"' in message.html
    assert last_await(send).kwargs == {"kind": EmailKind.BADGE, "user_id": SENDER_USER_ID}
