"""Credential sealing for tests, apart so a suite that never reads a sealed row imports no cipher."""

import json
from types import SimpleNamespace

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.services.envelope.cipher import (
    SECRET_BYTES,
    CredentialCell,
    CredentialColumn,
    DataKey,
    ProviderCredentialCell,
    SealedCell,
)
from app.services.providers.provider_credentials_service import ProviderConfig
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


class InMemoryCredentialStore:
    """The credential store's Mongo rows, sealed under the instance's test data key exactly as the service writes them."""

    def __init__(self) -> None:
        self.ciphertexts: dict[str, str] = {}

    def save(
        self,
        provider: str,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        account_id: str | None = None,
        api_secret: str | None = None,
    ) -> None:
        config = ProviderConfig(
            api_key=api_key,
            base_url=base_url,
            model=None,
            preset=None,
            account_id=account_id,
            api_secret=api_secret,
        )
        cell = ProviderCredentialCell(provider)
        self.ciphertexts[provider] = test_data_key(cell.user_id).seal(
            cell, json.dumps(config.model_dump())
        )

    async def find_by_provider(self, provider: str) -> SimpleNamespace | None:
        ciphertext = self.ciphertexts.get(provider)
        if ciphertext is None:
            return None
        return SimpleNamespace(provider=provider, data_encrypted=ciphertext)

    async def upsert_encrypted(self, provider: str, data_encrypted: str) -> None:
        self.ciphertexts[provider] = data_encrypted

    async def delete(self, provider: str) -> bool:
        return self.ciphertexts.pop(provider, None) is not None
