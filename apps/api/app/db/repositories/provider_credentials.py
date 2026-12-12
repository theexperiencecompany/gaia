"""Repository for the provider_credentials table: encrypted provider configs.

One row per user-configured provider, holding only the Fernet ciphertext of the JSON payload
(encryption lives in provider_credentials_service), addressed by its UNIQUE provider and written
as upserts. No cache: the service layer owns the short-TTL decrypted-payload cache, and the raw
row is only read on its miss path.
"""

from app.constants.providers import CredentialProviderName
from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.integrations import ProviderCredentialRow
from app.models.runtime_models import ProviderCredentialDocument, ProviderCredentialUpdate


class ProviderCredentialsRepository(
    PostgresRepository[ProviderCredentialDocument, ProviderCredentialUpdate]
):
    table = ProviderCredentialRow
    document_model = ProviderCredentialDocument
    update_model = ProviderCredentialUpdate
    uses_object_id = True
    identity_field = "provider"

    async def find_by_provider(
        self, provider: CredentialProviderName
    ) -> ProviderCredentialDocument | None:
        """Return the stored credential for provider, or None when unconfigured."""
        return await self.get(provider)

    async def exists(self, provider: CredentialProviderName) -> bool:
        """Whether a stored credential row exists for provider."""
        return await self._exists(ProviderCredentialRow.provider == provider)

    async def upsert_encrypted(self, provider: CredentialProviderName, data_encrypted: str) -> None:
        """Insert or replace the ciphertext for provider in one statement."""
        await self.upsert(provider, ProviderCredentialUpdate(data_encrypted=data_encrypted))


provider_credentials_repository = ProviderCredentialsRepository()
