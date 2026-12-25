"""Provider-agnostic sending and Jinja2 template rendering for platform email."""

from collections.abc import Callable, Collection
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.config.settings import settings
from app.constants.email import GAIA_MAIL_HEADER, UNMAILABLE_TLDS
from app.db.repositories.outbox import outbox_repository
from app.models.email_models import EmailMessage
from app.models.outbox_models import OutboundEmail, OutboxPayload, Owed
from app.services.email.providers import every_email_provider, get_email_provider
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


def _outbound(message: EmailMessage) -> OutboxPayload:
    return OutboundEmail(message=message)


async def send_email(
    message: EmailMessage,
    *,
    user_id: str | None,
    owed_as: Callable[[EmailMessage], OutboxPayload] = _outbound,
) -> None:
    """Owe the email, stamped as GAIA's, to the outbox, which sends it within seconds and retries for about four hours.

    A repeat of its idempotency key owes nothing new. Inside a unit of work the email commits
    with the change. user_id is the account it goes to: none goes out while that account waits
    to be erased, unless owed_as makes it that deletion's own, and erasing deletes it.
    """
    mailable = [address for address in message.to if _is_mailable(address)]
    if len(mailable) < len(message.to):
        log.warning("email.unmailable_recipient", dropped=len(message.to) - len(mailable))
    if mailable:
        stamped = {**(message.headers or {}), GAIA_MAIL_HEADER: "1"}
        payload = owed_as(message.model_copy(update={"to": mailable, "headers": stamped}))
        await outbox_repository.add(
            [Owed(payload=payload, key=message.idempotency_key)], user_id=user_id
        )


async def forget_recipient(address: str, sent_keys: Collection[str]) -> None:
    """Have every provider set up here forget an address and the emails sent to it under these keys."""
    for provider in every_email_provider():
        if await provider.is_configured():
            await provider.forget(address, sent_keys)
