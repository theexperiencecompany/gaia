"""Which of a provider's integrations a connect request means.

A provider can be reached more than one way (the GitHub integration and the GitHub CLI,
Stripe's CLI and its SDK). Every path that ends in a connect card ranks them here.
"""

import re

from app.config.oauth_config import get_integration_by_id, integrations_for_provider
from app.models.connector_auth import CliLoginAuth
from app.models.oauth_models import OAuthIntegration


def request_words(request: str | None) -> set[str]:
    """Return the lowercase words of a user's request."""
    return set(re.findall(r"[a-z0-9]+", (request or "").lower()))


def surface_rank(integration_id: str, name: str, words: set[str]) -> tuple[int, int]:
    """Sort key, best first: how fully the request names the surface, then whether it signs in.

    A surface the request names in full (every word of its id or name) beats one it does not;
    the more words that takes, the more specific the surface ("GitHub CLI" over "GitHub"). With
    nothing named, a connector that only takes a key ranks below one that signs in.
    """
    named = max(
        (
            len(surface_words)
            for surface_words in (request_words(integration_id), request_words(name))
            if surface_words <= words
        ),
        default=0,
    )
    integration = get_integration_by_id(integration_id)
    spec = integration.connector_config if integration else None
    asks_for_a_key = spec is not None and not isinstance(spec.auth[0], CliLoginAuth)
    return -named, int(asks_for_a_key)


def preferred_surface(integration_id: str, request: str | None) -> OAuthIntegration | None:
    """Return the sibling surface the request means more than integration_id, if one beats it."""
    integration = get_integration_by_id(integration_id)
    if integration is None:
        return None
    words = request_words(request)
    best = integration
    for sibling in integrations_for_provider(integration.provider_key):
        if sibling.available and surface_rank(sibling.id, sibling.name, words) < surface_rank(
            best.id, best.name, words
        ):
            best = sibling
    return None if best.id == integration_id else best
