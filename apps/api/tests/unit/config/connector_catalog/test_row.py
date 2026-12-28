"""The catalog's key-method builders: one secret field, bound exactly where the method says."""

from app.config.connector_catalog.row import bearer_key, env_key
from app.models.connector_auth import AuthKind, CredentialField, KeyAuth


def test_an_env_key_binds_one_token_field_to_its_env_var() -> None:
    assert env_key("GH_TOKEN", "GitHub token", "https://github.com/settings/tokens") == KeyAuth(
        kind=AuthKind.KEY,
        fields=[CredentialField(name="token", label="GitHub token")],
        env={"GH_TOKEN": "{token}"},
        token_url="https://github.com/settings/tokens",
    )


def test_a_bearer_key_binds_one_api_key_field_to_the_authorization_header() -> None:
    assert bearer_key("Resend API key", "https://resend.com/api-keys") == KeyAuth(
        kind=AuthKind.KEY,
        fields=[CredentialField(name="api_key", label="Resend API key")],
        headers={"Authorization": "Bearer {api_key}"},
        token_url="https://resend.com/api-keys",
    )
