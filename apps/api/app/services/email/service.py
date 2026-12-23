"""Provider-agnostic sending and Jinja2 template rendering for platform email."""

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.constants.email import GAIA_MAIL_HEADER
from app.services.email.models import EmailMessage
from app.services.email.providers import get_email_provider

TEMPLATES_DIR = Path(__file__).resolve().parents[2] / "templates"

jinja_env = Environment(
    loader=FileSystemLoader(TEMPLATES_DIR),
    autoescape=select_autoescape(["html", "xml"]),
)


def render_email_template(template_name: str, **context: object) -> str:
    return jinja_env.get_template(template_name).render(**context)


async def send_email(message: EmailMessage) -> None:
    """Stamp the message as GAIA's and send it through the configured provider. Raises on failure."""
    stamped = {**(message.headers or {}), GAIA_MAIL_HEADER: "1"}
    await get_email_provider().send(message.model_copy(update={"headers": stamped}))
