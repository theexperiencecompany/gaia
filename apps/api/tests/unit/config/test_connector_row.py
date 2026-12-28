"""The helpers a catalog connector is written with, down to the exact spec they produce."""

from app.config.connector_catalog.row import (
    RestApi,
    basic_key,
    bearer_key,
    env_key,
    header_key,
)
from app.models.connector_auth import AuthKind, BasicAuth, CredentialField, KeyAuth

KEYS_PAGE = "https://acme.com/keys"


def _key(field: str, **placement: object) -> KeyAuth:
    return KeyAuth.model_validate(
        {
            "kind": AuthKind.KEY,
            "fields": [CredentialField(name=field, label="Acme key")],
            "token_url": KEYS_PAGE,
            **placement,
        }
    )


def test_each_key_helper_puts_the_key_where_the_provider_reads_it() -> None:
    assert env_key("ACME_TOKEN", "Acme key", KEYS_PAGE) == _key(
        "token", env={"ACME_TOKEN": "{token}"}
    )
    assert env_key("ACME_TOKEN", "Acme key", KEYS_PAGE, {"ACME_QUIET": "1"}) == _key(
        "token", env={"ACME_TOKEN": "{token}", "ACME_QUIET": "1"}
    )
    assert bearer_key("Acme key", KEYS_PAGE) == _key(
        "api_key", headers={"Authorization": "Bearer {api_key}"}
    )
    assert header_key("X-Api-Key", "Acme key", KEYS_PAGE) == _key(
        "api_key", headers={"X-Api-Key": "{api_key}"}
    )
    assert header_key("Authorization", "Acme key", KEYS_PAGE, "Token {api_key}") == _key(
        "api_key", headers={"Authorization": "Token {api_key}"}
    )
    assert basic_key("Acme key", KEYS_PAGE, "x") == _key(
        "api_key", basic=BasicAuth(username="{api_key}", password="x")
    )


ACME = RestApi(
    id="acme",
    name="Acme",
    domain="acme.com",
    capability="Orders and invoices.",
    base_url="https://api.acme.com/v1",
    auth=bearer_key("Acme key", KEYS_PAGE),
    verify="/me",
    guidance="Page with cursor.",
    actions=(("Orders", "GET /orders"),),
)


def test_a_rest_api_becomes_a_whole_catalog_row() -> None:
    row = ACME._replace(verify_query="limit=1", identity="user.email").row()

    assert (row.id, row.name, row.category) == ("acme-api", "Acme API", "developer")
    assert row.spec == {
        "kind": "rest",
        "provider_domain": "acme.com",
        "capability": "Orders and invoices.",
        "rest": {"base_url": "https://api.acme.com/v1"},
        "auth": [bearer_key("Acme key", KEYS_PAGE)],
        "usage": {"guidance": "Page with cursor."},
        "actions": [{"label": "Orders", "call": "GET /orders"}],
        "allowed_hosts": ["api.acme.com"],
        "verify": {
            "args": ["GET", "/me", "--query", "limit=1"],
            "identity": {"json_path": "user.email"},
        },
    }


def test_a_rest_api_with_a_templated_host_names_its_own_and_verifies_without_a_query() -> None:
    row = ACME._replace(
        category="business", base_url="https://{site}.acme.com", allowed_host="*.acme.com"
    ).row()

    assert row.category == "business"
    assert row.spec["allowed_hosts"] == ["*.acme.com"]
    assert row.spec["verify"] == {"args": ["GET", "/me"], "identity": {"json_path": None}}
