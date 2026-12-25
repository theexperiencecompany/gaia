"""Email notification channel adapter.

Sends through the platform email service (app/services/email). A deployment that
cannot email users (can_email_users) is an ops precondition: the adapter skips
with a structured log. A failed send raises and the orchestrator records the channel
as failed.

A notification whose details' kind has a renderer in the registry the adapter is built
with is rendered by it, and one that renderer cannot render fails at transform. Anything
else renders the plain-notification template.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Protocol, override

from app.config.settings import settings
from app.constants.email import EMAIL_TOPICS, EmailKind
from app.constants.log_tags import LogTag
from app.constants.notifications import DeliveryChannelType, NotificationChannel, NotificationKind
from app.db.repositories.users import user_repository
from app.models.email_models import EmailMessage
from app.models.notification.notification_models import (
    ChannelDeliveryStatus,
    NotificationRequest,
)
from app.services.email.service import can_email_users, send_email
from app.services.notification.channels.base import ChannelAdapter
from app.services.notification.email_templates import render_plain_notification_email
from app.services.notification.unsubscribe import build_unsubscribe_url
from shared.py.wide_events import log

_DEFAULT_SUBJECT = "GAIA"


class RenderableEmail(Protocol):
    """An email ready to send once its recipient's unsubscribe link is known."""

    @property
    def kind(self) -> EmailKind:
        """What the email is, which decides the topic that turns it off."""
        ...

    def render(self, unsubscribe_url: str) -> tuple[str, str]:
        """Return the email's (subject, html)."""
        ...


#: Turns a notification of its kind into its email; raises when it cannot be rendered.
EmailRenderer = Callable[[NotificationRequest], Awaitable[RenderableEmail]]
EmailRenderers = Mapping[NotificationKind, EmailRenderer]


@dataclass(frozen=True)
class PlainEmail:
    """A notification's title and body in the plain-notification template."""

    title: str
    body: str
    kind: EmailKind
    #: The subject when it is not the title.
    subject: str | None = None

    def render(self, unsubscribe_url: str) -> tuple[str, str]:
        title = self.title or _DEFAULT_SUBJECT
        html = render_plain_notification_email(title, self.body, unsubscribe_url)
        return self.subject or title, html


class EmailChannelAdapter(ChannelAdapter[RenderableEmail]):
    """Sends notification content to the user's email address."""

    def __init__(self, renderers: EmailRenderers) -> None:
        self._renderers = renderers

    @property
    @override
    def channel_type(self) -> DeliveryChannelType:
        return NotificationChannel.EMAIL

    @override
    def can_handle(self, notification: NotificationRequest) -> bool:
        """Claim every notification.

        deliver decides skip vs send.
        """
        return True

    @override
    async def transform(self, notification: NotificationRequest) -> RenderableEmail:
        details = notification.details
        renderer = self._renderers.get(details.kind) if details is not None else None
        if renderer is None:
            content = notification.content
            quiet_brief = details is not None and details.kind is NotificationKind.BRIEFING_NOTE
            return PlainEmail(
                title=content.title,
                body=content.body,
                kind=EmailKind.BRIEF if quiet_brief else EmailKind.NOTIFICATION,
                subject=content.email_subject,
            )
        return await renderer(notification)

    @override
    async def deliver(self, content: RenderableEmail, user_id: str) -> ChannelDeliveryStatus:
        if not await can_email_users():
            log.info(f"{LogTag.NOTIFICATION} Email skipped: ESP not configured")
            return self._skipped("email: provider or EMAIL_UNSUBSCRIBE_SECRET not configured")

        user = await user_repository.get(user_id)
        if user is None:
            return self._skipped("email: no user on file")

        topic = EMAIL_TOPICS[content.kind]
        if topic is None:
            raise ValueError(f"a {content.kind} email is not a notification")
        subject, html = content.render(build_unsubscribe_url(user_id, topic))
        owed = await send_email(
            EmailMessage(
                sender=settings.EMAIL_FROM,
                to=[user.email],
                subject=subject,
                html=html,
            ),
            kind=content.kind,
            user_id=user_id,
        )
        return self._success() if owed else self._skipped(f"email: {topic} is turned off")
