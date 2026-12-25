"""Unit tests for the platform email delivery path.

Covers what test_email_senders.py does not: the Resend adapter itself
(provider-level params), the service delegation + real template rendering,
and the support/pro senders (per-recipient isolation).
"""

from collections.abc import Generator, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
import json
import re
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import resend
from resend.exceptions import ResendError

from app.config.settings import settings
from app.constants.email import EMAIL_TOPICS, GAIA_MAIL_HEADER, EmailKind, EmailTopic
from app.constants.log_tags import LogTag
from app.models.email_models import EmailMessage
from app.models.outbox_models import AccountDeletionEmail, OutboundEmail, Owed, UserEmail
from app.models.support_models import SupportEmailNotification, SupportRequestType
from app.models.user_models import UserDocument
from app.services.email.providers.resend_provider import ResendEmailProvider
from app.services.email.service import can_email_users, render_email_template, send_email
from app.services.email.visit_tags import tag_visits
from app.services.notification.unsubscribe import build_unsubscribe_url
from app.services.providers.provider_credentials_service import ProviderConfig
from tests.helpers import InMemoryCredentialStore, captured_wide_event, last_await

SERVICE_MOD = "app.services.email.service"
SENDERS_MOD = "app.services.email.senders"
PROVIDER_MOD = "app.services.email.providers.resend_provider"

SUPPORT_EMAIL = "support@heygaia.io"
PRO_USER_ID = "507f1f77bcf86cd799439011"


def _support_notification(**overrides: object) -> SupportEmailNotification:
    data: dict[str, object] = {
        "user_name": "Alice",
        "user_email": "alice@example.com",
        "ticket_id": "TKT-1",
        "type": SupportRequestType.SUPPORT,
        "title": "Cannot log in",
        "description": "It says invalid credentials",
        "created_at": datetime.now(UTC),
        "attachments": [],
    }
    data.update(overrides)
    return SupportEmailNotification.model_validate(data)


@pytest.fixture
def mock_resend():
    """Fresh Resend module seams per test — call-history isolation matters.

    The credential-store resolver is bound to a stored key so no test touches
    Postgres; the provider applies it before every send/contact call.
    """
    with (
        patch(f"{PROVIDER_MOD}.settings") as m_settings,
        patch(f"{PROVIDER_MOD}.resend.Emails.send", new_callable=MagicMock) as m_send,
        patch(f"{PROVIDER_MOD}.resend.Contacts.create", new_callable=MagicMock) as m_contact,
        patch(
            f"{PROVIDER_MOD}.resolve_resend_config",
            new=AsyncMock(
                return_value=ProviderConfig(
                    api_key="re-stored",
                )
            ),
        ),
    ):
        m_settings.RESEND_API_KEY = "re_fake"
        m_settings.RESEND_AUDIENCE_ID = ""
        yield m_settings, m_send, m_contact


class TestResendCredential:
    @pytest.fixture(autouse=True)
    def _isolated_sdk_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(resend, "api_key", None)
        monkeypatch.setattr(settings, "RESEND_API_KEY", None)

    async def test_the_stored_resend_key_is_the_one_the_sdk_sends_with(
        self, selfhost_credential_store: InMemoryCredentialStore
    ) -> None:
        selfhost_credential_store.save("resend", api_key="re-stored")  # pragma: allowlist secret
        with patch(f"{PROVIDER_MOD}.resend.Emails.send", new_callable=MagicMock):
            await ResendEmailProvider().send(
                EmailMessage(sender="a@b.c", to=["d@e.f"], subject="s", html="<p>h</p>")
            )

        assert resend.api_key == "re-stored"  # pragma: allowlist secret

    async def test_a_key_saved_in_settings_alone_makes_email_ready(
        self, selfhost_credential_store: InMemoryCredentialStore
    ) -> None:
        selfhost_credential_store.save("resend", api_key="re-stored")  # pragma: allowlist secret
        assert await ResendEmailProvider().is_configured() is True

    @pytest.mark.usefixtures("selfhost_credential_store")
    async def test_email_is_not_ready_without_a_key(self) -> None:
        assert await ResendEmailProvider().is_configured() is False

    @pytest.mark.usefixtures("selfhost_credential_store")
    async def test_no_key_anywhere_refuses_to_send_naming_both_fixes(self) -> None:
        with (
            patch(f"{PROVIDER_MOD}.resend.Emails.send", new_callable=MagicMock) as send,
            pytest.raises(RuntimeError) as raised,
        ):
            await ResendEmailProvider().send(
                EmailMessage(sender="a@b.c", to=["d@e.f"], subject="s", html="<p>h</p>")
            )

        assert str(raised.value) == (
            "Resend is not configured: store a Resend credential in "
            "Settings or set RESEND_API_KEY to send email."
        )
        send.assert_not_called()


class TestResendProviderSend:
    async def test_sends_full_params(self, mock_resend):
        m_settings, m_send, m_contact = mock_resend
        provider = ResendEmailProvider()

        await provider.send(
            EmailMessage(
                sender="GAIA <no-reply@heygaia.io>",
                to=["alice@example.com"],
                subject="Hello",
                html="<p>hi</p>",
                reply_to="support@heygaia.io",
            )
        )

        params = m_send.call_args[0][0]
        assert params["from"] == "GAIA <no-reply@heygaia.io>"
        assert params["to"] == ["alice@example.com"]
        assert params["subject"] == "Hello"
        assert params["html"] == "<p>hi</p>"
        assert params["reply_to"] == "support@heygaia.io"

    async def test_omits_reply_to_when_unset(self, mock_resend):
        m_settings, m_send, m_contact = mock_resend
        provider = ResendEmailProvider()

        plain = EmailMessage(sender="s", to=["a@example.com"], subject="t", html="h")
        assert await provider.send(plain) is True

        params = m_send.call_args[0][0]
        assert "reply_to" not in params

    @pytest.mark.regression
    async def test_forwards_the_idempotency_key(self, mock_resend):
        """A retried send with the same key is dropped by Resend instead of mailed twice."""
        m_settings, m_send, m_contact = mock_resend
        provider = ResendEmailProvider()

        await provider.send(
            EmailMessage(
                sender="s", to=["a@example.com"], subject="t", html="h", idempotency_key="k-1"
            )
        )

        assert m_send.call_args[0][1] == {"idempotency_key": "k-1"}

    async def test_two_emails_that_name_no_key_never_share_one(self, mock_resend):
        m_settings, m_send, m_contact = mock_resend
        provider = ResendEmailProvider()

        for _ in range(2):
            await provider.send(
                EmailMessage(sender="s", to=["a@example.com"], subject="t", html="h")
            )

        first, second = (call.args[1]["idempotency_key"] for call in m_send.call_args_list)
        assert first and second and first != second

    async def test_records_the_resend_message_id(self, mock_resend):
        """The wide event carries Resend's id, so a delivery can be traced in Resend."""
        m_settings, m_send, m_contact = mock_resend
        m_send.return_value = {"id": "re_msg_123"}
        provider = ResendEmailProvider()

        async with captured_wide_event() as event:
            await provider.send(
                EmailMessage(sender="s", to=["a@example.com"], subject="t", html="h")
            )

        assert event["resend_message_id"] == "re_msg_123"

    async def test_failure_propagates(self, mock_resend):
        m_settings, m_send, m_contact = mock_resend
        m_send.side_effect = RuntimeError("resend down")
        provider = ResendEmailProvider()

        with pytest.raises(RuntimeError, match="resend down"):
            await provider.send(
                EmailMessage(sender="s", to=["a@example.com"], subject="t", html="h")
            )

    async def test_audience_opt_in_splits_name(self, mock_resend):
        m_settings, m_send, m_contact = mock_resend
        m_settings.RESEND_AUDIENCE_ID = "aud-1"
        provider = ResendEmailProvider()

        await provider.add_contact("alice@example.com", "Alice Marie Smith")

        params = m_contact.call_args[0][0]
        assert params["email"] == "alice@example.com"
        assert params["first_name"] == "Alice"
        assert params["last_name"] == "Marie Smith"
        assert params["unsubscribed"] is False
        assert params["audience_id"] == "aud-1"

    async def test_add_contact_noop_without_audience(self, mock_resend):
        m_settings, m_send, m_contact = mock_resend
        provider = ResendEmailProvider()

        await provider.add_contact("alice@example.com")

        m_contact.assert_not_called()


@pytest.fixture
def owed() -> Iterator[AsyncMock]:
    """Every email handed to the outbox, instead of its table."""
    with patch(f"{SERVICE_MOD}.outbox_repository") as repository:
        repository.add = AsyncMock(return_value=1)
        yield repository.add


class TestSendEmail:
    async def test_the_email_is_owed_once_under_its_key_for_the_account_it_goes_to(
        self, owed: AsyncMock
    ) -> None:
        message = EmailMessage(
            sender="s",
            to=["a@example.com"],
            subject="t",
            html="h",
            idempotency_key="k-1",
            headers={"X-Own": "kept"},
        )

        async with captured_wide_event() as event:
            before = datetime.now(UTC)
            await send_email(message, kind=EmailKind.SUPPORT, user_id=PRO_USER_ID, step="reply")

        [[email]] = last_await(owed).args
        about = email.payload.about
        assert before <= about.owed_at <= datetime.now(UTC)
        # Stamped, so a mail job reading the inbox knows it for GAIA's own.
        stamped = message.model_copy(update={"headers": {"X-Own": "kept", GAIA_MAIL_HEADER: "1"}})
        owed.assert_awaited_once_with(
            [
                Owed(
                    payload=OutboundEmail(
                        message=stamped,
                        about=UserEmail(
                            user_id=PRO_USER_ID,
                            kind=EmailKind.SUPPORT,
                            step="reply",
                            owed_at=about.owed_at,
                        ),
                    ),
                    key="k-1",
                )
            ],
            user_id=PRO_USER_ID,
        )
        assert "warnings" not in event

    async def test_its_links_to_gaia_say_which_email_they_are_in(self, owed: AsyncMock) -> None:
        html = f'<a href="{settings.FRONTEND_URL}/c">Open</a>'
        message = EmailMessage(sender="s", to=["a@example.com"], subject="t", html=html)

        await send_email(message, kind=EmailKind.BILLING, user_id=None, step="renewed")

        [[email]] = last_await(owed).args
        assert email.payload.message.html == tag_visits(html, EmailKind.BILLING, "renewed") != html

    async def test_a_deletions_own_email_is_owed_as_that_deletion(self, owed: AsyncMock) -> None:
        asked = datetime(2026, 12, 25, 9, tzinfo=UTC)
        html = f'<a href="{settings.FRONTEND_URL}/login">Restore</a>'
        message = EmailMessage(sender="s", to=["a@example.com"], subject="t", html=html)

        await send_email(
            message,
            kind=EmailKind.ACCOUNT,
            user_id=PRO_USER_ID,
            owed_as=lambda finished: AccountDeletionEmail(
                user_id=PRO_USER_ID, requested_at=asked, message=finished
            ),
        )

        [[email]] = last_await(owed).args
        tagged = tag_visits(html, EmailKind.ACCOUNT, None)
        assert email.payload == AccountDeletionEmail(
            user_id=PRO_USER_ID,
            requested_at=asked,
            message=message.model_copy(update={"html": tagged, "headers": {GAIA_MAIL_HEADER: "1"}}),
        )

    async def test_an_email_that_could_not_be_owed_is_the_callers_to_handle(
        self, owed: AsyncMock
    ) -> None:
        owed.side_effect = RuntimeError("database down")

        with pytest.raises(RuntimeError, match="database down"):
            await send_email(
                EmailMessage(sender="s", to=["a@example.com"], subject="t", html="h"),
                kind=EmailKind.SUPPORT,
                user_id=None,
            )

    @pytest.mark.parametrize(
        "address",
        [
            "user@gaia.local",
            "user@eval.gaia.local",
            "a@example.test",
            "root@localhost",
            '"a@b"@localhost',
        ],
    )
    async def test_a_test_address_is_never_mailed(self, owed: AsyncMock, address: str) -> None:
        """Regression: 173 emails to eval users bounced off the production domain in December 2026."""
        sent = await send_email(
            EmailMessage(sender="s", to=[address], subject="t", html="h"),
            kind=EmailKind.SUPPORT,
            user_id=None,
        )

        assert sent is False
        owed.assert_not_awaited()

    async def test_a_test_address_does_not_cost_the_real_recipient_their_email(
        self, owed: AsyncMock
    ) -> None:
        to = ["user@gaia.local", "real@local.com"]
        async with captured_wide_event() as event:
            await send_email(
                EmailMessage(sender="s", to=to, subject="t", html="h"),
                kind=EmailKind.SUPPORT,
                user_id=None,
            )

        [[owed_email]] = last_await(owed).args
        assert owed_email.payload.message.to == ["real@local.com"]
        assert owed_email.payload.about is None
        [warning] = event["warnings"]
        assert (warning["msg"], warning["dropped"]) == ("email.unmailable_recipient", 1)


READER = UserDocument(id=PRO_USER_ID, email="a@example.com")
OPTIONAL_KINDS = [(kind, topic) for kind, topic in EMAIL_TOPICS.items() if topic is not None]


@pytest.fixture
def reader(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """Store the account every optional email here goes to."""
    monkeypatch.setattr(settings, "EMAIL_UNSUBSCRIBE_SECRET", "unit-test-secret")
    get = AsyncMock(return_value=READER)
    monkeypatch.setattr(f"{SERVICE_MOD}.user_repository.get", get)
    return get


def _optional(topic: EmailTopic, headers: dict[str, str] | None = None) -> EmailMessage:
    html = f'<a href="{build_unsubscribe_url(PRO_USER_ID, topic)}">Unsubscribe</a>'
    return EmailMessage(sender="s", to=["a@example.com"], subject="t", html=html, headers=headers)


class TestOptionalEmail:
    def test_every_kind_says_what_turns_it_off(self) -> None:
        assert set(EMAIL_TOPICS) == set(EmailKind)
        assert {topic for _, topic in OPTIONAL_KINDS} == set(EmailTopic)

    @pytest.mark.parametrize(("kind", "topic"), OPTIONAL_KINDS)
    async def test_it_goes_out_with_the_mail_apps_own_unsubscribe_button(
        self, owed: AsyncMock, reader: AsyncMock, kind: EmailKind, topic: EmailTopic
    ) -> None:
        message = _optional(topic, headers={"X-Other": "kept"})

        assert await send_email(message, kind=kind, user_id=PRO_USER_ID) is True

        reader.assert_awaited_once_with(PRO_USER_ID)
        [[sent]] = last_await(owed).args
        assert sent.payload.message.headers == {
            GAIA_MAIL_HEADER: "1",
            "X-Other": "kept",
            "List-Unsubscribe": f"<{build_unsubscribe_url(PRO_USER_ID, topic)}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        }

    @pytest.mark.parametrize(("kind", "topic"), OPTIONAL_KINDS)
    @pytest.mark.parametrize("off", ["email", "topic"])
    async def test_it_never_reaches_someone_who_turned_it_off(
        self, owed: AsyncMock, reader: AsyncMock, kind: EmailKind, topic: EmailTopic, off: str
    ) -> None:
        """Regression: badge emails ignored the opt-out and carried no way to give one."""
        choice = (
            {"notification_channel_prefs": {"email": False}}
            if off == "email"
            else {"email_topic_prefs": {topic: False}}
        )
        reader.return_value = READER.model_copy(update=choice)

        assert await send_email(_optional(topic), kind=kind, user_id=PRO_USER_ID) is False

        owed.assert_not_awaited()

    async def test_turning_tips_off_leaves_results_on(
        self, owed: AsyncMock, reader: AsyncMock
    ) -> None:
        reader.return_value = READER.model_copy(
            update={"email_topic_prefs": {EmailTopic.TIPS: False}}
        )

        await send_email(
            _optional(EmailTopic.UPDATES), kind=EmailKind.NOTIFICATION, user_id=PRO_USER_ID
        )

        owed.assert_awaited_once()

    async def test_a_deleted_account_gets_nothing(self, owed: AsyncMock, reader: AsyncMock) -> None:
        reader.return_value = None

        sent = await send_email(
            _optional(EmailTopic.TIPS), kind=EmailKind.BADGE, user_id=PRO_USER_ID
        )

        assert sent is False
        owed.assert_not_awaited()

    async def test_one_without_its_unsubscribe_link_is_refused(
        self, owed: AsyncMock, reader: AsyncMock
    ) -> None:
        with pytest.raises(
            ValueError, match="^an email about tips must show its unsubscribe link$"
        ):
            await send_email(
                _optional(EmailTopic.UPDATES), kind=EmailKind.BADGE, user_id=PRO_USER_ID
            )
        owed.assert_not_awaited()

    async def test_one_with_no_account_to_turn_it_off_is_refused(self, owed: AsyncMock) -> None:
        message = EmailMessage(sender="s", to=["a@example.com"], subject="t", html="h")

        with pytest.raises(
            ValueError, match="^an email about tips needs the account that can turn"
        ):
            await send_email(message, kind=EmailKind.BADGE, user_id=None)
        owed.assert_not_awaited()

    @pytest.mark.parametrize(
        "kind", [kind for kind, topic in EMAIL_TOPICS.items() if topic is None]
    )
    async def test_what_the_account_needs_is_sent_to_someone_who_turned_email_off(
        self, owed: AsyncMock, reader: AsyncMock, kind: EmailKind
    ) -> None:
        reader.return_value = READER.model_copy(
            update={"notification_channel_prefs": {"email": False}}
        )
        message = EmailMessage(sender="s", to=["a@example.com"], subject="t", html="h")

        assert await send_email(message, kind=kind, user_id=PRO_USER_ID) is True

        [[sent]] = last_await(owed).args
        assert sent.payload.message.headers == {GAIA_MAIL_HEADER: "1"}


class TestServiceDelegation:
    @pytest.mark.parametrize(
        ("ready", "secret", "expected"),
        [(True, "s", True), (False, "s", False), (True, None, False), (True, "", False)],
    )
    async def test_users_are_mailed_only_with_a_ready_provider_and_a_signing_secret(
        self, ready: bool, secret: str | None, expected: bool, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "EMAIL_UNSUBSCRIBE_SECRET", secret)
        provider = AsyncMock()
        provider.is_configured.return_value = ready
        with patch(f"{SERVICE_MOD}.get_email_provider", return_value=provider):
            assert await can_email_users() is expected

    def test_renders_real_template(self):
        html = render_email_template(
            "welcome.html",
            user_name="Alice",
            contact_email="aryan@heygaia.io",
            discord_url="https://discord.heygaia.io",
            whatsapp_url="https://whatsapp.heygaia.io",
            twitter_url="https://twitter.com/trygaia",
        )

        assert "Alice" in html
        assert "aryan@heygaia.io" in html

    def test_template_renders_without_optional_name(self):
        html = render_email_template(
            "welcome.html",
            user_name=None,
            contact_email="aryan@heygaia.io",
            discord_url="d",
            whatsapp_url="w",
            twitter_url="t",
        )

        assert "Hey" in html


class TestSendSupportTeamNotification:
    async def test_message_contract(self):
        with (
            patch(f"{SENDERS_MOD}.send_email", new_callable=AsyncMock) as m_send,
            patch(
                f"{SENDERS_MOD}.render_email_template", return_value="<h1>ticket</h1>"
            ) as m_render,
        ):
            from app.services.email.senders import send_support_team_notification

            await send_support_team_notification(
                _support_notification(type=SupportRequestType.FEATURE), SUPPORT_EMAIL
            )

        assert m_render.call_args.args[0] == "support_to_admin.html"
        message: EmailMessage = last_await(m_send).args[0]
        assert message.to == [SUPPORT_EMAIL]
        assert message.subject == "[TKT-1] New Feature Request: Cannot log in"
        assert message.reply_to == "alice@example.com"
        assert message.idempotency_key == f"support-email:TKT-1:{SUPPORT_EMAIL}"

    async def test_send_failure_propagates_so_the_job_can_retry(self):
        with (
            patch(
                f"{SENDERS_MOD}.send_email",
                new_callable=AsyncMock,
                side_effect=RuntimeError("smtp down"),
            ),
            patch(f"{SENDERS_MOD}.render_email_template", return_value="<h1>ticket</h1>"),
        ):
            from app.services.email.senders import send_support_team_notification

            with pytest.raises(RuntimeError, match="smtp down"):
                await send_support_team_notification(_support_notification(), SUPPORT_EMAIL)

    async def test_template_failure_propagates(self):
        with (
            patch(f"{SENDERS_MOD}.send_email", new_callable=AsyncMock) as m_send,
            patch(
                f"{SENDERS_MOD}.render_email_template",
                side_effect=RuntimeError("jinja boom"),
            ),
        ):
            from app.services.email.senders import send_support_team_notification

            with pytest.raises(RuntimeError, match="jinja boom"):
                await send_support_team_notification(_support_notification(), SUPPORT_EMAIL)

        m_send.assert_not_awaited()

    async def test_rendered_body_carries_every_ticket_field(self):
        notification = _support_notification(
            type=SupportRequestType.FEATURE,
            ticket_id="TKT-77",
            title="Dark mode please",
            description="Eyes hurt at night",
            user_name="Zed Zephyr",
            user_email="zed@example.com",
        )
        with patch(f"{SENDERS_MOD}.send_email", new_callable=AsyncMock) as m_send:
            from app.services.email.senders import send_support_team_notification

            await send_support_team_notification(notification, SUPPORT_EMAIL)

        html = last_await(m_send).args[0].html
        for expected in (
            "Feature Request",
            "[TKT-77]",
            "Dark mode please",
            "Eyes hurt at night",
            "Zed Zephyr",
            "zed@example.com",
            f"{settings.FRONTEND_URL}/admin/support/TKT-77",
        ):
            assert expected in html

    async def test_support_type_is_labelled_support_request(self):
        with patch(f"{SENDERS_MOD}.send_email", new_callable=AsyncMock) as m_send:
            from app.services.email.senders import send_support_team_notification

            await send_support_team_notification(_support_notification(), SUPPORT_EMAIL)

        html = last_await(m_send).args[0].html
        assert "Support Request" in html
        assert "Feature Request" not in html


class TestSendSupportToUserEmail:
    async def test_confirmation_message_contract(self):
        with (
            patch(f"{SENDERS_MOD}.send_email", new_callable=AsyncMock) as m_send,
            patch(f"{SENDERS_MOD}.render_email_template", return_value="<h1>got it</h1>"),
        ):
            from app.services.email.senders import send_support_to_user_email

            await send_support_to_user_email(_support_notification(), user_id=None)

        message: EmailMessage = last_await(m_send).args[0]
        assert message.to == ["alice@example.com"]
        assert message.subject == "[TKT-1] Your support request has been received"
        assert message.reply_to is None
        assert message.idempotency_key == "support-email:TKT-1:user"

    async def test_failure_propagates(self):
        with (
            patch(
                f"{SENDERS_MOD}.send_email",
                new_callable=AsyncMock,
                side_effect=RuntimeError("down"),
            ),
            patch(f"{SENDERS_MOD}.render_email_template", return_value="<h1>got it</h1>"),
        ):
            from app.services.email.senders import send_support_to_user_email

            with pytest.raises(RuntimeError, match="down"):
                await send_support_to_user_email(_support_notification(), user_id=None)

    async def test_rendered_body_carries_every_ticket_field(self):
        notification = _support_notification(
            type=SupportRequestType.FEATURE,
            ticket_id="TKT-88",
            title="Dark mode please",
            description="Eyes hurt at night",
            user_name="Zed Zephyr",
        )
        with patch(f"{SENDERS_MOD}.send_email", new_callable=AsyncMock) as m_send:
            from app.services.email.senders import send_support_to_user_email

            await send_support_to_user_email(notification, user_id=None)

        html = last_await(m_send).args[0].html
        for expected in (
            "Feature Request #TKT-88",
            "Dark mode please",
            "Eyes hurt at night",
            "Zed Zephyr",
        ):
            assert expected in html
        assert re.search(r"within\s+24 hours\s*<", html)

    async def test_support_type_is_labelled_support_request(self):
        with patch(f"{SENDERS_MOD}.send_email", new_callable=AsyncMock) as m_send:
            from app.services.email.senders import send_support_to_user_email

            await send_support_to_user_email(_support_notification(), user_id=None)

        html = last_await(m_send).args[0].html
        assert "Support Request #TKT-1" in html


class TestSendProSubscriptionEmail:
    async def test_welcome_message_contract(self):
        with (
            patch(f"{SENDERS_MOD}.send_email", new_callable=AsyncMock) as m_send,
            patch(f"{SENDERS_MOD}.render_email_template", return_value="<h1>welcome pro</h1>"),
        ):
            from app.services.email.senders import send_pro_subscription_email

            await send_pro_subscription_email(
                "Alice", "alice@example.com", user_id=PRO_USER_ID, idempotency_key="pro:sub_1"
            )

        message: EmailMessage = last_await(m_send).args[0]
        assert message.idempotency_key == "pro:sub_1"
        assert message.to == ["alice@example.com"]
        assert message.subject == "Welcome to GAIA Pro! 🚀"
        assert message.reply_to == "aryan@heygaia.io"
        assert message.html == "<h1>welcome pro</h1>"

    async def test_failure_propagates(self):
        """The failure is recorded against the user ID, the field every dashboard groups by, and carries no email address."""
        with (
            patch(
                f"{SENDERS_MOD}.send_email",
                new_callable=AsyncMock,
                side_effect=RuntimeError("down"),
            ),
            patch(f"{SENDERS_MOD}.render_email_template", return_value="<h1>welcome pro</h1>"),
        ):
            from app.services.email.senders import send_pro_subscription_email

            async with captured_wide_event() as event:
                with pytest.raises(RuntimeError, match="down"):
                    await send_pro_subscription_email(
                        "Alice",
                        "alice@example.com",
                        user_id=PRO_USER_ID,
                        idempotency_key="pro:sub_1",
                    )

        assert event["errors"] == [
            {
                "msg": f"{LogTag.MAIL} Failed to send pro subscription email to",
                "user": {"id": PRO_USER_ID},
                "error": "down",
                "error_type": "RuntimeError",
            }
        ]


class TestResendProviderRemoveContact:
    @pytest.mark.parametrize("code", [404, "404"])
    async def test_a_contact_already_gone_is_removed(self, code: int | str) -> None:
        with _audience_refusing(code) as remove:
            await ResendEmailProvider().remove_contact("mira@example.com")
        remove.assert_called_once_with(audience_id="aud", email="mira@example.com")

    @pytest.mark.parametrize("code", [401, 429, 500])
    async def test_any_other_refusal_fails_the_step(self, code: int) -> None:
        with _audience_refusing(code), pytest.raises(ResendError):
            await ResendEmailProvider().remove_contact("mira@example.com")

    async def test_an_instance_with_no_audience_removes_nothing(self) -> None:
        with (
            _audience_refusing(500) as remove,
            patch(f"{PROVIDER_MOD}.settings.RESEND_AUDIENCE_ID", None),
        ):
            await ResendEmailProvider().remove_contact("mira@example.com")
        remove.assert_not_called()


class TestResendProviderForget:
    """Taking an address off the suppression list, whose endpoint the pinned SDK has no call for."""

    @pytest.fixture
    def http(self, mock_resend: object) -> Iterator[MagicMock]:
        del mock_resend
        client = MagicMock()
        with patch("resend.default_http_client", client):
            yield client

    @pytest.mark.parametrize(
        ("status", "answer"),
        [
            (200, {"object": "suppression", "id": "s1", "deleted": True}),
            (404, {"statusCode": 404, "name": "not_found", "message": "Suppression not found"}),
        ],
    )
    async def test_the_address_is_off_the_list(
        self, http: MagicMock, status: int, answer: dict[str, object]
    ) -> None:
        http.request.return_value = (json.dumps(answer).encode(), status, _JSON)

        await ResendEmailProvider().forget("mira+a/b@example.com", ["key"])

        [asked] = http.request.call_args_list
        assert (asked.kwargs["method"], asked.kwargs["url"]) == (
            "delete",
            "https://api.resend.com/suppressions/mira%2Ba%2Fb%40example.com",
        )
        # What the SDK sends with a delete of its own.
        assert asked.kwargs["json"] == {}
        assert asked.kwargs["headers"]["Authorization"] == "Bearer re-stored"

    async def test_a_key_that_may_only_send_fails_the_erasure(self, http: MagicMock) -> None:
        refused = {"statusCode": 401, "name": "restricted_api_key", "message": "only send emails"}
        http.request.return_value = (json.dumps(refused).encode(), 401, _JSON)

        with pytest.raises(ResendError, match="only send emails"):
            await ResendEmailProvider().forget("mira@example.com", [])


_JSON = {"content-type": "application/json"}


@contextmanager
def _audience_refusing(code: int | str) -> Generator[MagicMock]:
    refusal = ResendError(code, "error", "refused", "")
    with (
        patch(f"{PROVIDER_MOD}.settings.RESEND_AUDIENCE_ID", "aud"),
        patch.object(ResendEmailProvider, "_apply_api_key", AsyncMock()),
        patch(f"{PROVIDER_MOD}.resend.Contacts.remove", side_effect=refusal) as remove,
    ):
        yield remove
