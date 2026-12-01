"""Contract tests for ProviderCredentialsRepository against real Mongo: one ciphertext row per provider."""

from __future__ import annotations

from collections import Counter

from cryptography.fernet import Fernet
from motor.motor_asyncio import AsyncIOMotorCollection
import pytest

from app.db.repositories.provider_credentials import ProviderCredentialsRepository
from app.scripts import credential_backfill
from app.scripts.credential_backfill import PROVIDER_STORE, UNREADABLE
from app.services.envelope import sealing
from app.services.envelope.cipher import CredentialPurpose, ProviderCredentialCell
from app.services.envelope.sealing import audited_open
from app.services.runtime.secrets_store import fernet_key_from


@pytest.fixture
def repo(raw_collection: AsyncIOMotorCollection) -> ProviderCredentialsRepository:
    return ProviderCredentialsRepository()


async def test_an_unconfigured_provider_has_no_row(repo: ProviderCredentialsRepository) -> None:
    assert await repo.find_by_provider("openai") is None
    assert await repo.exists("openai") is False


async def test_a_save_writes_one_row_and_a_resave_replaces_its_ciphertext(
    repo: ProviderCredentialsRepository, raw_collection: AsyncIOMotorCollection
) -> None:
    await repo.upsert_encrypted("openai", "cipher-1")
    await repo.upsert_encrypted("openai", "cipher-2")
    await repo.upsert_encrypted("gemini", "cipher-g")

    stored = await repo.find_by_provider("openai")
    assert stored is not None
    assert (stored.provider, stored.data_encrypted) == ("openai", "cipher-2")
    assert await repo.exists("openai") is True
    assert await raw_collection.count_documents({"provider": "openai"}) == 1
    assert await raw_collection.count_documents({}) == 2


async def test_the_backfill_seals_a_row_written_under_the_instance_secret_to_the_instance(
    repo: ProviderCredentialsRepository, credential_key: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def instance_secret() -> str:
        return "contract-instance-secret"

    monkeypatch.setattr(sealing, "get_instance_secret", instance_secret)
    legacy = Fernet(fernet_key_from(await instance_secret())).encrypt(b'{"api_key": "sk-old"}')
    await repo.upsert_encrypted("openai", legacy.decode())
    await repo.upsert_encrypted("gemini", "not-a-fernet-token")
    await repo.upsert_encrypted("tavily", "also-not-a-fernet-token")
    await repo.upsert_encrypted("exa", legacy.decode())
    await repo.upsert_encrypted("cohere", "v3.1.already-sealed")

    dry = Counter[tuple[str, str]]()
    await credential_backfill._backfill_providers(False, dry)
    assert dry == {
        (PROVIDER_STORE, "fernet"): 2,
        (PROVIDER_STORE, UNREADABLE): 2,
        (PROVIDER_STORE, "v3"): 1,
    }
    assert (await repo.find_by_provider("openai")).data_encrypted == legacy.decode()

    await credential_backfill._backfill_providers(True, Counter())
    sealed = (await repo.find_by_provider("openai")).data_encrypted
    cell = ProviderCredentialCell("openai")
    assert sealed.startswith("v3.1.")
    assert await audited_open(cell, sealed, CredentialPurpose.RUN) == '{"api_key": "sk-old"}'
    assert (await repo.find_by_provider("gemini")).data_encrypted == "not-a-fernet-token"
