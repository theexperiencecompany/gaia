"""ProviderCredentialsRepository on real Postgres: one ciphertext row per provider."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.constants.providers import CredentialProviderName
from app.db.repositories.provider_credentials import ProviderCredentialsRepository

pytestmark = pytest.mark.usefixtures("pg_engine")

repo = ProviderCredentialsRepository()


async def test_an_unconfigured_provider_has_no_row() -> None:
    assert await repo.find_by_provider(CredentialProviderName.OPENAI) is None
    assert await repo.exists(CredentialProviderName.OPENAI) is False


async def test_a_saved_provider_does_not_make_another_provider_exist() -> None:
    await repo.upsert_encrypted(CredentialProviderName.OPENAI, "cipher-1")

    assert await repo.exists(CredentialProviderName.GEMINI) is False


async def test_a_save_writes_one_row_and_a_resave_replaces_its_ciphertext(
    pg_engine: AsyncEngine,
) -> None:
    await repo.upsert_encrypted(CredentialProviderName.OPENAI, "cipher-1")
    await repo.upsert_encrypted(CredentialProviderName.OPENAI, "cipher-2")
    await repo.upsert_encrypted(CredentialProviderName.GEMINI, "cipher-g")

    stored = await repo.find_by_provider(CredentialProviderName.OPENAI)
    assert stored is not None
    assert (stored.provider, stored.data_encrypted) == ("openai", "cipher-2")
    assert await repo.exists(CredentialProviderName.OPENAI) is True
    async with pg_engine.connect() as connection:
        rows = await connection.execute(
            text("SELECT provider, data_encrypted FROM provider_credentials ORDER BY provider")
        )
        assert [tuple(row) for row in rows] == [("gemini", "cipher-g"), ("openai", "cipher-2")]
