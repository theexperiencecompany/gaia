"""Repository for the notes table: a user's notes, cached per user."""

from sqlalchemy import select

from app.constants.cache import NOTE_CACHE_PREFIX
from app.db.repositories.cache import CachePolicy, cached_query
from app.db.repositories.postgres_cached_base import CachedUserScopedPostgresRepository
from app.db.tables.productivity import NoteRow
from app.models.notes_models import NoteDocument, NoteSearchHit, NoteUpdate

#: Insertion order, as Mongo returned them; a note with no created_at predates the stamp, so it leads.
_OLDEST_FIRST = [("created_at", 1), ("id", 1)]


class NotesRepository(CachedUserScopedPostgresRepository[NoteDocument, NoteUpdate]):
    table = NoteRow
    document_model = NoteDocument
    update_model = NoteUpdate
    uses_object_id = True
    cache_policy = CachePolicy(prefix=NOTE_CACHE_PREFIX)

    @cached_query(list[NoteDocument])
    async def list_notes(self, *, user_id: str) -> list[NoteDocument]:
        """All of a user's notes, oldest first; cached, orphaned automatically on any write."""
        return await self._find(NoteRow.user_id == user_id, sort=_OLDEST_FIRST)

    async def search_by_plaintext(self, user_id: str, *, pattern: str) -> list[NoteSearchHit]:
        """Return the user's notes whose plaintext matches a case-insensitive regex (caller escapes it)."""
        rows = await self._rows(
            select(NoteRow.id, NoteRow.plaintext)
            .where(NoteRow.user_id == user_id, NoteRow.plaintext.regexp_match(pattern, "i"))
            .order_by(*self._order_by(_OLDEST_FIRST))
        )
        return [NoteSearchHit.model_validate(dict(row)) for row in rows]


note_repository = NotesRepository()
