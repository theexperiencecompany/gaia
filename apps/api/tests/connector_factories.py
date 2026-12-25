"""Connector spec and document factories, apart so suites that never touch a connector import none of its schema."""

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any, Literal
from unittest.mock import AsyncMock, patch

from app.constants.connectors import CONNECTOR_CATEGORY, MANAGED_BY_CONNECTOR
from app.models.connector_credentials import (
    KeyCredential,
)
from app.models.connector_models import ConnectorSpec, parse_connector_spec
from app.models.integration_models import ApprovedConnector, Integration
from app.services.integrations.integration_resolver import IntegrationResolver, ResolvedIntegration

ConnectorPreset = Literal[
    "cli", "cli_login", "cli_hosted", "rest", "rest_account", "rest_hosted", "sdk"
]

_GH_KEY: dict[str, Any] = {
    "kind": "key",
    "fields": [{"name": "token", "label": "personal access token"}],
    "env": {"GH_TOKEN": "{token}"},
    "token_url": "https://github.com/settings/tokens",
}
_GH_LOGIN: dict[str, Any] = {
    "kind": "cli_login",
    "args": ["auth", "login", "--web", "--hostname", "github.com"],
    "url_pattern": r"(https://github\.com/login/device)",
    "code_pattern": r"one-time code: ([A-Z0-9]{4}-[A-Z0-9]{4})",
    "captures": ["~/.config/gh"],
}
_GH_CLI: dict[str, Any] = {
    "kind": "cli",
    "provider_domain": "github.com",
    "capability": "Read your GitHub repositories and issues",
    "command": "gh",
    "auth": [_GH_KEY],
    "risk": {
        "read_commands": ["api", "repo list", "issue list"],
        "write_flags": ["-X", "--method", "-f"],
    },
    "allowed_hosts": ["api.github.com", "github.com"],
    "verify": {"args": ["api", "user"], "identity": {"json_path": "login"}},
}

_CONNECTOR_PRESETS: dict[ConnectorPreset, dict[str, Any]] = {
    "cli": _GH_CLI,
    "cli_login": {**_GH_CLI, "auth": [_GH_LOGIN, _GH_KEY]},
    "rest": {
        "kind": "rest",
        "provider_domain": "resend.com",
        "capability": "Send email and manage domains with Resend",
        "rest": {"base_url": "https://api.resend.com"},
        "auth": [
            {
                "kind": "key",
                "fields": [{"name": "api_key", "label": "Resend API key"}],
                "headers": {"Authorization": "Bearer {api_key}"},
            }
        ],
        "allowed_hosts": ["api.resend.com"],
        "verify": {"args": ["GET", "/domains"]},
    },
    "rest_account": {
        "kind": "rest",
        "provider_domain": "algolia.net",
        "capability": "Search and manage your Algolia indices",
        "rest": {"base_url": "https://{app_id}-dsn.algolia.net/1"},
        "auth": [
            {
                "kind": "key",
                "fields": [
                    {"name": "app_id", "label": "Application ID", "input": "text"},
                    {"name": "api_key", "label": "Admin API key"},
                ],
                "headers": {
                    "X-Algolia-API-Key": "{api_key}",
                    "X-Algolia-Application-Id": "{app_id}",
                },
            }
        ],
        "allowed_hosts": ["*.algolia.net"],
        "verify": {"args": ["GET", "/indexes"]},
    },
    "rest_hosted": {
        "kind": "rest",
        "provider_domain": "gitlab.com",
        "capability": "Read and manage your GitLab projects",
        "rest": {"base_url": "https://{host}/api/v4"},
        "auth": [
            {
                "kind": "key",
                "fields": [
                    {"name": "host", "label": "GitLab host", "input": "text"},
                    {"name": "token", "label": "Access token"},
                ],
                "headers": {"PRIVATE-TOKEN": "{token}"},
                "host_field": "host",
            }
        ],
        "allowed_hosts": ["gitlab.com"],
        "verify": {"args": ["GET", "/user"], "identity": {"json_path": "username"}},
    },
    "cli_hosted": {
        "kind": "cli",
        "provider_domain": "gitlab.com",
        "capability": "Read and manage your GitLab projects",
        "command": "glab",
        "auth": [
            {
                "kind": "key",
                "fields": [
                    {"name": "host", "label": "GitLab host", "input": "text"},
                    {"name": "token", "label": "Access token"},
                ],
                "env": {"GITLAB_HOST": "{host}", "GITLAB_TOKEN": "{token}"},
                "host_field": "host",
            }
        ],
        "risk": {"read_commands": ["api"]},
        "allowed_hosts": ["gitlab.com"],
        "verify": {"args": ["api", "user"], "identity": {"json_path": "username"}},
    },
    "sdk": {
        "kind": "sdk",
        "provider_domain": "openai.com",
        "capability": "Call OpenAI models",
        "sdk_runtime": "python",
        "install": [{"manager": "pip", "name": "openai", "version": "1.109.1"}],
        "auth": [
            {
                "kind": "key",
                "fields": [{"name": "api_key", "label": "OpenAI API key"}],
                "env": {"OPENAI_API_KEY": "{api_key}"},
            }
        ],
        "allowed_hosts": ["api.openai.com"],
        "verify": {"args": ["-c", "import openai; print(len(openai.OpenAI().models.list().data))"]},
    },
}


def make_connector_spec(kind: ConnectorPreset = "cli", **overrides: Any) -> ConnectorSpec:
    """Build a valid spec per preset: gh by key (cli) or by its login first (cli_login), Resend, Algolia, openai.

    The hosted presets are GitLab on the user's own host, over REST and through glab.
    """
    call = {"cli": "repo list", "rest": "GET /domains", "sdk": "models.list"}
    named = [{"label": "What it lists", "call": call[_CONNECTOR_PRESETS[kind]["kind"]]}]
    return parse_connector_spec({"actions": named, **_CONNECTOR_PRESETS[kind], **overrides})


def key_of(spec: ConnectorSpec, value: str) -> KeyCredential:
    """Fill every field of the spec's key method with one value, as a one-field key connects."""
    assert spec.key is not None
    return KeyCredential(values={field.name: value for field in spec.key.fields})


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
        icon_url="https://icons.example/connector.png",
        display_priority=0,
        is_featured=False,
        published_at=None,
    )


def approval_of(
    spec: ConnectorSpec, publisher_id: str | None = None, name: str = "Connector"
) -> ApprovedConnector:
    """Build the copy a user's connect approved; publisher None for a catalog connector."""
    return ApprovedConnector(name=name, description="", publisher_id=publisher_id, spec=spec)


@contextmanager
def stored_connectors(*docs: Integration) -> Generator[None]:
    """Serve these connector documents to IntegrationResolver, the one read every connector path makes.

    No user holds an approved copy, so a connector the user may not see resolves to nothing.
    """
    by_id = {doc.integration_id: doc for doc in docs}
    resolver = "app.services.integrations.integration_resolver"
    with (
        patch(f"{resolver}.integration_repository.get_custom", AsyncMock(side_effect=by_id.get)),
        patch(f"{resolver}.user_integration_repository.get_for_user", AsyncMock(return_value=None)),
    ):
        yield


async def resolve_connector_doc(doc: Integration) -> ResolvedIntegration:
    """Resolve a connector document the way every connector path reads it."""
    with stored_connectors(doc):
        resolved = await IntegrationResolver.resolve(doc.integration_id)
    assert resolved is not None
    return resolved
