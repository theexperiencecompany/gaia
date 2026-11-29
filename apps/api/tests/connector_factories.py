"""Connector spec and document factories, apart so suites that never touch a connector import none of its schema."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Literal
from unittest.mock import AsyncMock, patch

from app.constants.connectors import CONNECTOR_CATEGORY, MANAGED_BY_CONNECTOR
from app.models.connector_models import ConnectorSpec, parse_connector_spec
from app.models.integration_models import Integration
from app.services.integrations.integration_resolver import IntegrationResolver, ResolvedIntegration

ConnectorPreset = Literal["cli", "rest", "rest_account", "sdk"]

_CONNECTOR_PRESETS: dict[ConnectorPreset, dict[str, Any]] = {
    "cli": {
        "kind": "cli",
        "provider_domain": "github.com",
        "capability": "Read your GitHub repositories and issues",
        "command": "gh",
        "credential": {"env": ["GH_TOKEN"], "token_url": "https://github.com/settings/tokens"},
        "risk": {
            "read_commands": ["api", "repo list", "issue list"],
            "write_flags": ["-X", "--method", "-f"],
        },
        "allowed_hosts": ["api.github.com", "github.com"],
        "verify": {"args": ["api", "user"], "identity": {"json_path": "login"}},
    },
    "rest": {
        "kind": "rest",
        "provider_domain": "resend.com",
        "capability": "Send email and manage domains with Resend",
        "rest": {"base_url": "https://api.resend.com"},
        "allowed_hosts": ["api.resend.com"],
        "verify": {"args": ["GET", "/domains"]},
    },
    "rest_account": {
        "kind": "rest",
        "provider_domain": "algolia.net",
        "capability": "Search and manage your Algolia indices",
        "rest": {
            "base_url": "https://{secret_user}-dsn.algolia.net/1",
            "auth_header": "X-Algolia-API-Key",
            "auth_template": "{secret_password}",
            "account_header": "X-Algolia-Application-Id",
        },
        "allowed_hosts": ["*.algolia.net"],
        "verify": {"args": ["GET", "/indexes"]},
    },
    "sdk": {
        "kind": "sdk",
        "provider_domain": "openai.com",
        "capability": "Call OpenAI models",
        "sdk_runtime": "python",
        "install": [{"manager": "pip", "name": "openai", "version": "1.109.1"}],
        "credential": {"env": ["OPENAI_API_KEY"]},
        "allowed_hosts": ["api.openai.com"],
        "verify": {"args": ["-c", "import openai; print(len(openai.OpenAI().models.list().data))"]},
    },
}


def make_connector_spec(kind: ConnectorPreset = "cli", **overrides: Any) -> ConnectorSpec:
    """Build a valid connector spec per preset: gh (cli), Resend (rest), Algolia (rest_account), openai (sdk)."""
    return parse_connector_spec({**_CONNECTOR_PRESETS[kind], **overrides})


def make_connector_doc(
    connector_id: str, created_by: str, spec: ConnectorSpec, name: str = "Connector"
) -> Integration:
    """Build a private connector's integrations document."""
    return Integration(
        integration_id=connector_id,
        name=name,
        description="",
        category=CONNECTOR_CATEGORY,
        managed_by=MANAGED_BY_CONNECTOR,
        source="custom",
        is_public=False,
        created_by=created_by,
        connector_config=spec,
        icon_url=None,
        display_priority=0,
        is_featured=False,
        published_at=None,
        clone_count=0,
    )


@contextmanager
def stored_connectors(*docs: Integration) -> Iterator[None]:
    """Serve these connector documents to IntegrationResolver, the one read every connector path makes."""
    by_id = {doc.integration_id: doc for doc in docs}
    with patch(
        "app.services.integrations.integration_resolver.integration_repository.get_custom",
        AsyncMock(side_effect=by_id.get),
    ):
        yield


async def resolve_connector_doc(doc: Integration) -> ResolvedIntegration:
    """Resolve a connector document the way every connector path reads it."""
    with stored_connectors(doc):
        resolved = await IntegrationResolver.resolve(doc.integration_id)
    assert resolved is not None
    return resolved
