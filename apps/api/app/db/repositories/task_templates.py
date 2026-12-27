"""Repository for the task_templates table and the apps each template uses."""

from collections.abc import Collection, Sequence

from sqlalchemy import ColumnElement, delete, exists, func, inspect, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.repositories.postgres_base import ASCENDING, DESCENDING, PostgresRepository
from app.db.tables.identity import UserRow
from app.db.tables.integrations import IntegrationRow
from app.db.tables.tasks import TaskTemplateAppRow, TaskTemplateRow
from app.db.unit_of_work import unit_of_work
from app.models.task_template_models import (
    TaskTemplateDocument,
    TaskTemplateUpdate,
    TemplateAuthor,
)

#: GAIA's own first, then the newest.
_ORDER = [("is_featured", DESCENDING), ("published_at", DESCENDING), ("id", ASCENDING)]

#: The columns rows are read by.
_TEMPLATE_APP = inspect(TaskTemplateAppRow).columns
_INTEGRATION = inspect(IntegrationRow).columns
_USER = inspect(UserRow).columns


class TaskTemplateRepository(PostgresRepository[TaskTemplateDocument, TaskTemplateUpdate]):
    table = TaskTemplateRow
    document_model = TaskTemplateDocument
    update_model = TaskTemplateUpdate
    uses_object_id = False

    async def page(
        self,
        *,
        is_featured: bool | None,
        integration_id: str | None,
        limit: int,
        offset: int,
    ) -> list[TaskTemplateDocument]:
        """Return a page of templates, only GAIA's or only those that use one app when asked."""
        return await self._find(
            *_wanted(is_featured, integration_id), sort=_ORDER, limit=limit, skip=offset
        )

    async def count_wanted(self, *, is_featured: bool | None, integration_id: str | None) -> int:
        """Return how many templates page would list in all."""
        return await self._count(*_wanted(is_featured, integration_id))

    async def matching(self, words: Sequence[str], *, limit: int) -> list[TaskTemplateDocument]:
        """Return the templates with any of these lower-case words in their title or summary."""
        if not words:
            return []
        said = (func.lower(TaskTemplateRow.title), func.lower(TaskTemplateRow.summary))
        return await self._find(
            or_(*(func.strpos(part, word) > 0 for part in said for word in words)),
            sort=_ORDER,
            limit=limit,
        )

    async def featured(self, slugs: Collection[str]) -> list[TaskTemplateDocument]:
        """Return those of GAIA's own templates that have one of these slugs, in no order."""
        return await self._find(
            TaskTemplateRow.is_featured.is_(True), TaskTemplateRow.slug.in_(sorted(slugs))
        )

    async def by_reference(self, reference: str) -> TaskTemplateDocument | None:
        """Return the template a page's address names, by its slug or its id."""
        return await self._find_one(
            or_(TaskTemplateRow.slug == reference, TaskTemplateRow.id == reference)
        )

    async def published_by(self, user_id: str, template_id: str) -> TaskTemplateDocument | None:
        """Return the user's own template by the id of the task it was published from."""
        return await self._find_one(
            TaskTemplateRow.id == template_id, TaskTemplateRow.user_id == user_id
        )

    async def unpublish(self, user_id: str, template_id: str) -> bool:
        """Take a user's template off Explore; copies people made stay theirs."""
        return bool(
            await self._delete_where(
                TaskTemplateRow.id == template_id, TaskTemplateRow.user_id == user_id
            )
        )

    async def apps(self, template_ids: Collection[str]) -> dict[str, list[tuple[str, str]]]:
        """Return the id and name of each app every template uses, in order."""
        rows = await self._rows(
            select(
                TaskTemplateAppRow.template_id, IntegrationRow.integration_id, IntegrationRow.name
            )
            .join(IntegrationRow)
            .where(TaskTemplateAppRow.template_id.in_(sorted(template_ids)))
            .order_by(TaskTemplateAppRow.position)
        )
        found: dict[str, list[tuple[str, str]]] = {}
        for row in rows:
            found.setdefault(str(row[_TEMPLATE_APP.template_id]), []).append(
                (str(row[_INTEGRATION.integration_id]), str(row[_INTEGRATION.name]))
            )
        return found

    async def authors(self, user_ids: Collection[str]) -> dict[str, TemplateAuthor]:
        """Return the name and picture of each of these users."""
        rows = await self._rows(
            select(UserRow.id, UserRow.name, UserRow.picture).where(
                UserRow.id.in_(sorted(user_ids))
            )
        )
        return {
            str(row[_USER.id]): TemplateAuthor(
                name=row[_USER.name] or "", picture=row[_USER.picture]
            )
            for row in rows
        }

    @unit_of_work
    async def replace_apps(self, template_id: str, integration_ids: Sequence[str]) -> None:
        """Make these the apps a template uses, in this order."""
        await self._execute(
            delete(TaskTemplateAppRow).where(TaskTemplateAppRow.template_id == template_id)
        )
        if integration_ids:
            await self._execute(
                pg_insert(TaskTemplateAppRow).values(
                    [
                        {"template_id": template_id, "integration_id": app_id, "position": place}
                        for place, app_id in enumerate(integration_ids)
                    ]
                )
            )


def _wanted(is_featured: bool | None, integration_id: str | None) -> list[ColumnElement[bool]]:
    wanted: list[ColumnElement[bool]] = []
    if is_featured is not None:
        wanted.append(TaskTemplateRow.is_featured.is_(is_featured))
    if integration_id is not None:
        wanted.append(
            exists().where(
                TaskTemplateAppRow.template_id == TaskTemplateRow.id,
                TaskTemplateAppRow.integration_id == integration_id,
            )
        )
    return wanted


task_template_repository = TaskTemplateRepository()
