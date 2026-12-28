"""One catalog connector as data: its id, its name, and its connector spec, whose capability line is also its description."""

from typing import Any, NamedTuple
from urllib.parse import urlsplit

from app.constants.connectors import CONNECTOR_CATEGORY
from app.models.connector_auth import AuthKind, BasicAuth, CredentialField, KeyAuth


class CatalogRow(NamedTuple):
    id: str
    name: str
    # A ConnectorSpec as plain data; the catalog validates it at import.
    spec: dict[str, Any]
    # The section of the integrations page it is listed under.
    category: str = CONNECTOR_CATEGORY


def actions(*named: tuple[str, str]) -> list[dict[str, str]]:
    """Return what the user sees a connector can do, from (label, call) pairs."""
    return [{"label": label, "call": call} for label, call in named]


def env_key(env: str, label: str, token_url: str, plain: dict[str, str] | None = None) -> KeyAuth:
    """Build a key method for a CLI or SDK that reads one token from one env var, plus plain env it runs with."""
    return KeyAuth(
        kind=AuthKind.KEY,
        fields=[CredentialField(name="token", label=label)],
        env={env: "{token}", **(plain or {})},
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


def header_key(header: str, label: str, token_url: str, template: str = "{api_key}") -> KeyAuth:
    """Build a key method for a REST API that takes one key in a header of its own, or its own scheme."""
    return KeyAuth(
        kind=AuthKind.KEY,
        fields=[CredentialField(name="api_key", label=label)],
        headers={header: template},
        token_url=token_url,
    )


def basic_key(label: str, token_url: str, password: str) -> KeyAuth:
    """Build a key method for a REST API that takes one key as the Basic username, with a fixed password."""
    return KeyAuth(
        kind=AuthKind.KEY,
        fields=[CredentialField(name="api_key", label=label)],
        basic=BasicAuth(username="{api_key}", password=password),
        token_url=token_url,
    )


class RestApi(NamedTuple):
    """One REST connector: what differs between providers, without the spec shape they share."""

    # The provider's; row() says API after both. Composio's own integration for it may use the bare id.
    id: str
    name: str
    domain: str
    capability: str
    base_url: str
    auth: KeyAuth
    # A GET the provider refuses without a valid key, proven against the live API.
    verify: str
    guidance: str
    # What the user sees it can do: (label, call) pairs.
    actions: tuple[tuple[str, str], ...]
    # One name=value the verify needs, e.g. to page small.
    verify_query: str | None = None
    # Where the verify reply names the account; None when it names none.
    identity: str | None = None
    # Defaults to base_url's own host, so only a templated host names one.
    allowed_host: str | None = None
    category: str = CONNECTOR_CATEGORY

    def row(self) -> CatalogRow:
        """Return the connector as a catalog row."""
        query = ["--query", self.verify_query] if self.verify_query else []
        host = self.allowed_host or urlsplit(self.base_url).hostname
        return CatalogRow(
            id=f"{self.id}-api",
            name=f"{self.name} API",
            category=self.category,
            spec={
                "kind": "rest",
                "provider_domain": self.domain,
                "capability": self.capability,
                "rest": {"base_url": self.base_url},
                "auth": [self.auth],
                "usage": {"guidance": self.guidance},
                "actions": actions(*self.actions),
                "allowed_hosts": [host],
                "verify": {
                    "args": ["GET", self.verify, *query],
                    "identity": {"json_path": self.identity},
                },
            },
        )
