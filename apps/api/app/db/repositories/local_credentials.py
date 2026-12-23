"""Repository for the auth_credentials table: local-mode passwords.

Global, not user-scoped: the bootstrap gate (does the administrator exist) is a whole-table
question. Identity columns are write-once; only the bcrypt hash rotates, in place, never by
delete-and-recreate. The first account is an atomic claim, never check-then-create: its row
carries slot=admin and a partial unique index on slot admits at most one such row, even when
concurrent requests both read an empty table. Member rows carry no slot.
"""

from app.db.repositories.postgres_base import ASCENDING, PostgresRepository
from app.db.tables.identity import LocalCredentialRow
from app.models.auth_models import (
    ADMIN_CREDENTIAL_SLOT,
    LocalCredentialDocument,
    LocalCredentialUpdate,
)

_ADMIN = LocalCredentialRow.slot == ADMIN_CREDENTIAL_SLOT


class LocalCredentialsRepository(
    PostgresRepository[LocalCredentialDocument, LocalCredentialUpdate]
):
    table = LocalCredentialRow
    document_model = LocalCredentialDocument
    update_model = LocalCredentialUpdate
    uses_object_id = True
    identity_field = "user_id"

    async def get_by_user_id(self, user_id: str) -> LocalCredentialDocument | None:
        """Return the credential for one user, or None when they authenticate some other way."""
        return await self._find_one(LocalCredentialRow.user_id == user_id)

    async def get_admin(self) -> LocalCredentialDocument | None:
        """Return the bootstrap administrator's credential, or None before first signup."""
        return await self._find_one(_ADMIN)

    async def list_all(self) -> list[LocalCredentialDocument]:
        """Every local account, oldest first."""
        return await self._find(sort=[("created_at", ASCENDING)])

    async def try_create(self, doc: LocalCredentialDocument) -> LocalCredentialDocument | None:
        """Insert the credential, or return None when a unique key (the admin slot) is already held.

        INSERT ... ON CONFLICT DO NOTHING: of concurrent admin claims exactly one lands; the
        others wait on its transaction, then see its row and get None.
        """
        statement = (
            self._insert_statement(doc)
            .on_conflict_do_nothing()
            .returning(*self._document_columns())
        )
        return await self._one(statement)

    async def rotate_password(
        self, user_id: str, password_hash: str, *, from_version: int
    ) -> LocalCredentialDocument | None:
        """Store a new hash and bump the version; None when the credential moved on since from_version was read."""
        return await self._apply_update(
            user_id,
            LocalCredentialUpdate(password_hash=password_hash, token_version=from_version + 1),
            LocalCredentialRow.token_version == from_version,
        )

    async def admin_exists(self) -> bool:
        """Fast-path pre-check for the bootstrap gate; try_create is the authoritative one."""
        return await self._exists(_ADMIN)


local_credentials_repository = LocalCredentialsRepository()
