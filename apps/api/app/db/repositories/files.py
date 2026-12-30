"""Repository for the files table: what the user uploaded and the images GAIA made for them.

Every access is by the business file_id (UNIQUE) scoped to the owning user; the row id
(ObjectId) is incidental but surfaces as id because the update endpoint still returns it.
"""

from collections.abc import Sequence

from sqlalchemy import exists, or_, select, update as sql_update

from app.constants.files import BlobKind
from app.db.gaps import found_first
from app.db.repositories.postgres_base import UserScopedPostgresRepository
from app.db.tables.content import FileRow
from app.db.tables.vectors import DocumentEmbedding
from app.models.files_models import FileDocument, FileUpdate


class FilesRepository(UserScopedPostgresRepository[FileDocument, FileUpdate]):
    """File metadata, scoped to the owning user and addressed by file_id."""

    table = FileRow
    document_model = FileDocument
    update_model = FileUpdate
    blank_is_null = frozenset(("description",))
    uses_object_id = True
    identity_field = "file_id"

    async def get_by_file_id(self, file_id: str, user_id: str) -> FileDocument | None:
        """Return one file the user owns, or None."""
        return await self.get(file_id, user_id=user_id)

    async def find_by_ids_for_user(self, file_ids: list[str], user_id: str) -> list[FileDocument]:
        """Return the user's files among these ids, skipping unknown or foreign ids."""
        if not file_ids:
            return []
        return await self._find(FileRow.file_id.in_(file_ids), FileRow.user_id == user_id)

    async def urls_for_user(self, user_id: str) -> list[str]:
        """Return where every file of the user is stored."""
        return await self._distinct("url", FileRow.user_id == user_id)

    async def urls_in_conversations(
        self, user_id: str, conversation_ids: Sequence[str]
    ) -> list[str]:
        """Return where every file of these chats of the user is stored."""
        return await self._distinct(
            "url", FileRow.user_id == user_id, FileRow.conversation_id.in_(conversation_ids)
        )

    async def page_lacking_vectors(
        self, after_id: str | None, *, limit: int, user_id: str | None, model: str
    ) -> list[FileDocument]:
        """One file_id-ordered page of files with a summary and no document vector under model."""
        # pragma: no mutate start — ascending is any direction but -1
        gaps = found_first(
            select(FileRow.file_id).where(
                or_(FileRow.page_wise_summary.is_not(None), FileRow.description.is_not(None)),
                ~exists().where(
                    DocumentEmbedding.file_id == FileRow.file_id, DocumentEmbedding.model == model
                ),
            )
        )
        return await self._find(
            FileRow.file_id.in_(select(gaps.c.file_id)),
            *(() if user_id is None else (FileRow.user_id == user_id,)),
            *(() if after_id is None else (FileRow.file_id > after_id,)),
            sort=[("file_id", 1)],
            limit=limit,
        )
        # pragma: no mutate end

    async def find_for_conversation(self, conversation_id: str, user_id: str) -> list[FileDocument]:
        """Return every file the user uploaded in this conversation; the images GAIA made there are not."""
        return await self._find(
            FileRow.user_id
            == user_id,  # pragma: no mutate — the chat's key pins its files to one user
            FileRow.conversation_id == conversation_id,
            FileRow.kind == BlobKind.CHAT_UPLOAD,
        )

    async def find_ids_for_conversation(self, conversation_id: str, user_id: str) -> list[str]:
        """Return the user's file_ids visible in one conversation.

        Files uploaded before conversation scoping existed carry no conversation_id (the old
        web client never sent one), so they stay visible everywhere: do not "simplify" this to
        an exact conversation_id match.
        """
        return await self._distinct(
            "file_id",
            FileRow.user_id == user_id,
            or_(FileRow.conversation_id == conversation_id, FileRow.conversation_id.is_(None)),
        )

    async def apply_metadata_update(
        self, file_id: str, *, user_id: str, update: FileUpdate
    ) -> FileDocument | None:
        """Patch a file's editable metadata, always stamping updated_at; None when it is not theirs.

        An empty patch still bumps updated_at (the attach path records that it ran).
        """
        return await self._one(
            sql_update(FileRow)
            .where(FileRow.file_id == file_id, FileRow.user_id == user_id)
            .values(self._touching(self._dump(update, exclude_unset=True)))
            .returning(*self._document_columns())
        )

    async def delete_by_file_id(self, file_id: str, user_id: str) -> bool:
        """Delete one file the user owns; False when nothing matched."""
        return await self.delete(file_id, user_id=user_id)


file_repository = FilesRepository()
