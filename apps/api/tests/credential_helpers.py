"""Credential sealing for tests, apart so a suite that never reads a sealed row imports no cipher."""

from app.services.mcp.credential_cipher import (
    PRIMARY_KEY_ID,
    CredentialCell,
    CredentialColumn,
    KeyRing,
)
from tests.helpers import TEST_CREDENTIAL_KEY


def sealed_credential(
    user_id: str, integration_id: str, column: CredentialColumn, plaintext: str
) -> str:
    """Seal a value as the store does under TEST_CREDENTIAL_KEY, for a row a test builds by hand."""
    ring = KeyRing.from_settings(TEST_CREDENTIAL_KEY, {}, PRIMARY_KEY_ID)
    return ring.seal(CredentialCell(user_id, integration_id, column), plaintext)
