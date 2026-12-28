"""Repository for the projects table: a user's todo projects, cached per user; the default one is the Inbox."""

from sqlalchemy import func, select, true

from app.constants.cache import PROJECT_CACHE_PREFIX
from app.db.repositories.cache import CachePolicy, cached_query
from app.db.repositories.errors import RepositoryError
from app.db.repositories.postgres_cached_base import CachedUserScopedPostgresRepository
from app.db.repositories.todo_sql import shown
from app.db.tables.productivity import ProjectRow, TodoRow
from app.db.unit_of_work import unit_of_work
from app.models.todo_models import ProjectDocument, ProjectUpdate, ProjectWithCount

_TODO_COUNT = "todo_count"
_NEWEST_FIRST = [("created_at", -1)]


class ProjectsRepository(CachedUserScopedPostgresRepository[ProjectDocument, ProjectUpdate]):
    table = ProjectRow
    document_model = ProjectDocument
    update_model = ProjectUpdate
    blank_is_null = frozenset(("description",))
    uses_object_id = True
    cache_policy = CachePolicy(prefix=PROJECT_CACHE_PREFIX)

    async def get_default_inbox(self, user_id: str) -> ProjectDocument | None:
        """Return the user's default Inbox project, or None if not created yet."""
        return await self._find_one(ProjectRow.user_id == user_id, ProjectRow.is_default.is_(True))

    async def delete_all_for_user(self, user_id: str) -> int:
        """Delete every project owned by user_id (dev-data reset, after its todos); returns the count."""
        return await self._delete_where(ProjectRow.user_id == user_id)

    @unit_of_work
    async def get_or_create_inbox(self, user_id: str) -> ProjectDocument:
        """Return the user's Inbox project, creating it on first access; one Inbox per user, however many ask."""
        inbox = ProjectDocument(
            user_id=user_id,
            name="Inbox",
            description="Default project for new todos",
            color="#6B7280",
            is_default=True,
        )
        # pragma: no mutate start — only the one-inbox index can conflict here
        insert_inbox = (
            self._insert_statement(inbox)
            .on_conflict_do_nothing(
                index_elements=[ProjectRow.user_id], index_where=ProjectRow.is_default == true()
            )
            .returning(*self._document_columns())
        )
        # pragma: no mutate end
        created = await self._one(insert_inbox)
        if created is not None:
            await self._after_write([created])
            return created
        existing = await self.get_default_inbox(user_id)
        if existing is None:
            raise RepositoryError("projects: the inbox insert conflicted, yet no inbox exists")
        return existing

    @cached_query(list[ProjectWithCount])
    async def list_with_counts(self, *, user_id: str) -> list[ProjectWithCount]:
        """All of a user's projects, newest first, each with its todo count.

        todo_count is eventually consistent: this query cache is orphaned by project writes, not
        todo writes, so a count can lag a todo move by up to REPO_QUERY_TTL.
        """
        # pragma: no mutate start — a foreign key pins a todo to its project's own user
        todo_count = (
            select(func.count())
            .where(TodoRow.project_id == ProjectRow.id, TodoRow.user_id == user_id, shown())
            .scalar_subquery()
            .label(_TODO_COUNT)
        )
        # pragma: no mutate end
        rows = await self._rows(
            select(*self._document_columns(), todo_count)
            .where(ProjectRow.user_id == user_id)
            .order_by(*self._order_by(_NEWEST_FIRST))
        )
        return [
            ProjectWithCount.model_validate(
                {**self._to_model(row).model_dump(), _TODO_COUNT: row[_TODO_COUNT]}
            )
            for row in rows
        ]


project_repository = ProjectsRepository()
