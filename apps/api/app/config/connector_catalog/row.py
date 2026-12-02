"""One catalog connector as data: its id, its name, and its connector spec, whose capability line is also its description."""

from typing import Any, NamedTuple

from app.models.connector_auth import AuthKind, CredentialField, KeyAuth


class CatalogRow(NamedTuple):
    id: str
    name: str
    # A ConnectorSpec as plain data; the catalog validates it at import.
    spec: dict[str, Any]


def env_key(env: str, label: str, token_url: str) -> KeyAuth:
    """Build a key method for a CLI or SDK that reads one token from one env var."""
    return KeyAuth(
        kind=AuthKind.KEY,
        fields=[CredentialField(name="token", label=label)],
        env={env: "{token}"},
        token_url=token_url,
    )


def bearer_key(label: str, token_url: str) -> KeyAuth:
    """Build a key method for a REST API that takes one key as an Authorization: Bearer header."""
    return KeyAuth(
        kind=AuthKind.KEY,
        fields=[CredentialField(name="api_key", label=label)],
        headers={"Authorization": "Bearer {api_key}"},
        token_url=token_url,
    )
