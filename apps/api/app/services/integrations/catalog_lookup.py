"""Find catalog integrations: by a guessed name, by provider, and the surface a request means.

A provider can be reached more than one way (the GitHub integration and the GitHub CLI,
Stripe's CLI and its SDK). Every path that ends in a connect card ranks them here.
"""

import re

from app.config.oauth_config import (
    all_integrations,
    get_integration_by_id,
    integrations_for_provider,
)
from app.models.connector_auth import CliLoginAuth
from app.models.connector_models import ConnectorSpec, SdkConnectorSpec
from app.models.oauth_models import OAuthIntegration


def catalog_connectors_for_provider(provider_key: str) -> list[OAuthIntegration]:
    """Return the connectors GAIA ships for one provider."""
    return [i for i in integrations_for_provider(provider_key) if i.connector_config]


def is_shipped(spec: ConnectorSpec) -> bool:
    """Say whether GAIA wrote this exact spec, so every host in it is one GAIA chose."""
    return any(i.connector_config == spec for i in all_integrations())


def sibling_surfaces(integration_id: str) -> list[OAuthIntegration]:
    """Return the other integrations reaching the same provider as integration_id."""
    integration = get_integration_by_id(integration_id)
    if integration is None:
        return []
    return [
        i for i in integrations_for_provider(integration.provider_key) if i.id != integration_id
    ]


def catalog_connectors_named(word: str) -> list[OAuthIntegration]:
    """Return the catalog connectors a guessed id means: "vercel" is vercel-cli, "flyio" is flyctl."""
    word = re.sub(r"[^a-z0-9]", "", word.lower())
    if not word:
        return []
    return [
        i
        for i in all_integrations()
        if i.connector_config is not None
        and word
        in (
            i.id.split("-")[0],
            i.connector_config.provider_domain.split(".")[0],
            i.connector_config.provider_domain.replace(".", ""),
        )
    ]


def resolve_catalog_connector(word: str) -> OAuthIntegration | None:
    """Return the one catalog connector a guessed id unambiguously means, else None.

    A provider's bare name never means its SDK when GAIA also ships its CLI or API.
    """
    named = catalog_connectors_named(word)
    named = [i for i in named if not isinstance(i.connector_config, SdkConnectorSpec)] or named
    return named[0] if len(named) == 1 else None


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
    for sibling in sibling_surfaces(integration_id):
        if sibling.available and surface_rank(sibling.id, sibling.name, words) < surface_rank(
            best.id, best.name, words
        ):
            best = sibling
    return None if best.id == integration_id else best
