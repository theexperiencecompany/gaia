"""One catalog connector as data: its id, its name, and its connector spec, whose capability line is also its description."""

from typing import Any, NamedTuple


class CatalogRow(NamedTuple):
    id: str
    name: str
    # A ConnectorSpec as plain data; the catalog validates it at import.
    spec: dict[str, Any]


def env_key(env: str, label: str, token_url: str) -> dict[str, Any]:
    """Build a key method for a CLI or SDK that reads one token from one env var."""
    return {
        "kind": "key",
        "fields": [{"name": "token", "label": label}],
        "env": {env: "{token}"},
        "token_url": token_url,
    }


def bearer_key(label: str, token_url: str) -> dict[str, Any]:
    """Build a key method for a REST API that takes one key as an Authorization: Bearer header."""
    return {
        "kind": "key",
        "fields": [{"name": "api_key", "label": label}],
        "headers": {"Authorization": "Bearer {api_key}"},
        "token_url": token_url,
    }
