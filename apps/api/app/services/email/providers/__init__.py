"""Which adapter sends GAIA's email, and which one keeps the marketing audience."""

from collections.abc import Callable
from functools import lru_cache

from app.config.settings import settings
from app.constants.email import EmailProviderName
from app.services.email.providers.base import EmailProvider, MarketingContactsProvider
from app.services.email.providers.cloudflare_provider import CloudflareEmailProvider
from app.services.email.providers.resend_provider import ResendEmailProvider

_PROVIDER_FACTORIES: dict[EmailProviderName, Callable[[], EmailProvider]] = {
    EmailProviderName.RESEND: ResendEmailProvider,
    EmailProviderName.CLOUDFLARE: CloudflareEmailProvider,
}


@lru_cache(maxsize=1)
def get_email_provider() -> EmailProvider:
    return _PROVIDER_FACTORIES[settings.EMAIL_PROVIDER]()


def every_email_provider() -> list[EmailProvider]:
    """Return every adapter: one that sent before EMAIL_PROVIDER changed still keeps addresses."""
    return [make() for make in _PROVIDER_FACTORIES.values()]


def get_marketing_contacts() -> MarketingContactsProvider | None:
    """Return the keeper of the marketing audience, which is Resend's whoever sends; None without one."""
    return ResendEmailProvider() if settings.RESEND_AUDIENCE_ID else None
