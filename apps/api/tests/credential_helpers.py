"""Credential sealing for tests, apart so a suite that never reads a sealed row imports no cipher."""

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.services.mcp.credential_cipher import (
    SECRET_BYTES,
    CredentialCell,
    CredentialColumn,
    DataKey,
    SealedCell,
)
from tests.helpers import TEST_CREDENTIAL_KEY


def test_data_key(user_id: str) -> DataKey:
    """The data key a test user's values seal under when no Postgres holds a real one: stable per user."""
    secret = HKDF(
        algorithm=hashes.SHA256(), length=SECRET_BYTES, salt=None, info=user_id.encode()
    ).derive(TEST_CREDENTIAL_KEY.encode())
    return DataKey(user_id=user_id, version=1, secret=secret)


async def memory_data_key(user_id: str) -> DataKey:
    return test_data_key(user_id)


def sealed_credential(
    user_id: str, integration_id: str, column: CredentialColumn, plaintext: str
) -> str:
    """Seal a value as the store does under the user's test data key, for a row a test builds by hand."""
    return test_data_key(user_id).seal(CredentialCell(user_id, integration_id, column), plaintext)


def opened(cell: SealedCell, sealed: str) -> str:
    """Open a value the store sealed under the cell owner's test data key."""
    return test_data_key(cell.user_id).open(cell, sealed).plaintext
