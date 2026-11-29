"""Resolve a guessed connector id ("flyio") to the catalog connector it means."""

import re

from app.config.oauth_config import all_integrations
from app.models.oauth_models import OAuthIntegration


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
    """Return the one catalog connector a guessed id unambiguously means, else None."""
    named = catalog_connectors_named(word)
    return named[0] if len(named) == 1 else None
