"""Repository for the user_instructions table.

One row per (user_id, integration_id) (UNIQUE, NULLs equal): a NULL integration is the global
scope. Callers name a scope; scope_integration_id turns it into the key. Writes carry an optional
expected revision so two editors cannot silently overwrite each other: the guard is part of the
one statement that writes.
"""

from sqlalchemy import update as sql_update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.repositories.postgres_base import UserScopedPostgresRepository
from app.db.tables.identity import UserInstructionsRow
from app.models.user_instructions_models import (
    InstructionsEditor,
    UserInstructionsDocument,
    UserInstructionsUpdate,
    scope_integration_id,
)
from shared.py.ids import new_object_id


class UserInstructionsRepository(
    UserScopedPostgresRepository[UserInstructionsDocument, UserInstructionsUpdate]
):
    table = UserInstructionsRow
    document_model = UserInstructionsDocument
    update_model = UserInstructionsUpdate
    uses_object_id = True

    async def get_record(self, user_id: str, scope: str) -> UserInstructionsDocument | None:
        return await self._find_one(
            UserInstructionsRow.user_id == user_id,
            UserInstructionsRow.integration_id.is_not_distinct_from(scope_integration_id(scope)),
        )

    async def all_nonempty(self, user_id: str) -> list[UserInstructionsDocument]:
        return await self._find(
            UserInstructionsRow.user_id == user_id, UserInstructionsRow.content != ""
        )

    async def write(
        self,
        user_id: str,
        scope: str,
        *,
        content: str,
        updated_by: InstructionsEditor,
        expected_revision: int | None,
    ) -> UserInstructionsDocument | None:
        """Replace a scope's content and bump its revision; None when expected_revision is stale.

        expected_revision None writes unconditionally. 0 claims the scope is unwritten: an
        existing record refuses it unless it is still at revision 0.
        """
        written: dict[str, object] = {
            "content": content,
            "updated_by": updated_by.value,
        }
        bumped = {**written, "revision": UserInstructionsRow.revision + 1}
        integration_id = scope_integration_id(scope)
        if expected_revision is not None and expected_revision > 0:
            return await self._one(
                sql_update(UserInstructionsRow)
                .where(
                    UserInstructionsRow.user_id == user_id,
                    UserInstructionsRow.integration_id.is_not_distinct_from(integration_id),
                    UserInstructionsRow.revision == expected_revision,
                )
                .values(bumped)
                .returning(*self._document_columns())
            )
        statement = (
            pg_insert(UserInstructionsRow)
            .values(
                id=new_object_id(),
                user_id=user_id,
                integration_id=integration_id,
                revision=1,
                **written,
            )
            .on_conflict_do_update(
                index_elements=[UserInstructionsRow.user_id, UserInstructionsRow.integration_id],
                set_=bumped,
                where=None if expected_revision is None else UserInstructionsRow.revision == 0,
            )
            .returning(*self._document_columns())
        )
        return await self._one(statement)


user_instructions_repository = UserInstructionsRepository()
