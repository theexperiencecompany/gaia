"""Provider-agnostic sending and Jinja2 template rendering for platform email."""

from collections.abc import Callable, Collection
from datetime import UTC, datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.config.settings import settings
from app.constants.email import (
    EMAIL_TOPICS,
    GAIA_MAIL_HEADER,
    UNMAILABLE_TLDS,
    EmailKind,
    EmailTopic,
)
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.users import user_repository
from app.models.email_models import EmailMessage
from app.models.outbox_models import OutboundEmail, OutboxPayload, Owed, UserEmail
from app.services.email.providers import every_email_provider, get_email_provider
from app.services.email.visit_tags import tag_visits
from app.services.notification.channel_preferences import wants_email
from app.services.notification.unsubscribe import (
    build_unsubscribe_headers,
    build_unsubscribe_url,
)
from shared.py.wide_events import log

TEMPLATES_DIR = Path(__file__).resolve().parents[2] / "templates"

jinja_env = Environment(
    loader=FileSystemLoader(TEMPLATES_DIR),
    autoescape=select_autoescape(["html", "xml"]),
)


def render_email_template(template_name: str, **context: object) -> str:
    return jinja_env.get_template(template_name).render(**context)


async def can_email_users() -> bool:
    """Whether mail to users can go out: a provider that can send, and signed unsubscribe links."""
    return bool(settings.EMAIL_UNSUBSCRIBE_SECRET) and await get_email_provider().is_configured()


def _is_mailable(address: str) -> bool:
    domain = address.rpartition("@")[2]
    return domain.rpartition(".")[2].lower() not in UNMAILABLE_TLDS


async def send_email(
    message: EmailMessage,
    *,
    kind: EmailKind,
    user_id: str | None,
    step: str | None = None,
    owed_as: Callable[[EmailMessage], OutboxPayload] | None = None,
) -> bool:
    """Owe the email to the outbox, which retries for about four hours; False means it was not owed.

    A repeat of its idempotency key owes nothing new, and a unit of work commits it with the change.
    An optional kind goes only to someone who left its topic on. None goes to an account waiting
    to be erased, unless owed_as makes it that deletion's own. step says which one of its kind it is.
    """
    topic = EMAIL_TOPICS[kind]
    if topic is not None:
        optional = await _with_unsubscribe(message, topic, user_id)
        if optional is None:
            log.info("email.turned_off", kind=kind.value, topic=topic.value)
            return False
        message = optional

    mailable = [address for address in message.to if _is_mailable(address)]
    if len(mailable) < len(message.to):
        log.warning("email.unmailable_recipient", dropped=len(message.to) - len(mailable))
    if not mailable:
        return False
    message = message.model_copy(
        update={
            "to": mailable,
            "html": tag_visits(message.html, kind, step),
            # So a mail job reading an inbox knows it for GAIA's own.
            "headers": {**(message.headers or {}), GAIA_MAIL_HEADER: "1"},
        }
    )
    payload = (
        owed_as(message)
        if owed_as
        else OutboundEmail(
            message=message,
            about=UserEmail(user_id=user_id, kind=kind, step=step, owed_at=datetime.now(UTC))
            if user_id
            else None,
        )
    )
    await outbox_repository.add(
        [Owed(payload=payload, key=message.idempotency_key)], user_id=user_id
    )
    return True


async def _with_unsubscribe(
    message: EmailMessage, topic: EmailTopic, user_id: str | None
) -> EmailMessage | None:
    """Return the email with its one-click unsubscribe headers; None when its reader turned topic off."""
    if user_id is None:
        raise ValueError(f"an email about {topic} needs the account that can turn it off")
    user = await user_repository.get(user_id)
    if user is None or not wants_email(user, topic):
        return None
    url = build_unsubscribe_url(user_id, topic)
    if url not in message.html:
        raise ValueError(f"an email about {topic} must show its unsubscribe link")
    headers = {**(message.headers or {}), **build_unsubscribe_headers(url)}
    return message.model_copy(update={"headers": headers})


async def forget_recipient(address: str, sent_keys: Collection[str]) -> None:
    """Have every provider set up here forget an address and the emails sent to it under these keys."""
    for provider in every_email_provider():
        if await provider.is_configured():
            await provider.forget(address, sent_keys)
