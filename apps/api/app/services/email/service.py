"""Provider-agnostic sending and Jinja2 template rendering for platform email."""

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.config.settings import settings
from app.constants.email import UNMAILABLE_TLDS
from app.services.email.models import EmailMessage
from app.services.email.providers import get_email_provider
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


async def send_email(message: EmailMessage) -> None:
    """Send through the configured provider, to the recipients that can exist. Raises on failure."""
    mailable = [address for address in message.to if _is_mailable(address)]
    if len(mailable) < len(message.to):
        log.warning("email.unmailable_recipient", dropped=len(message.to) - len(mailable))
    if mailable:
        await get_email_provider().send(message.model_copy(update={"to": mailable}))
