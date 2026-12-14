"""Repository for the skills table: the installed-skills registry.

Global, keyed by a caller-minted UUID. A system skill, shared by every user, has no owner.
"""

from sqlalchemy import ColumnElement, or_

from app.agents.skills.models import Skill, SkillUpdate
from app.db.repositories.postgres_base import DESCENDING, PostgresRepository
from app.db.tables.automation import SkillRow

_NEWEST_FIRST = [("installed_at", DESCENDING)]
_LIST_LIMIT = 500


def _on(integration_id: str | None) -> ColumnElement[bool]:
    """Match the skills run under integration_id; None matches the executor's."""
    if integration_id is None:
        return SkillRow.integration_id.is_(None)
    return SkillRow.integration_id == integration_id


def _owned_by(user_id: str | None) -> ColumnElement[bool]:
    """Match the skills of user_id; None matches the system skills."""
    if user_id is None:
        return SkillRow.user_id.is_(None)
    return SkillRow.user_id == user_id


class SkillsRepository(PostgresRepository[Skill, SkillUpdate]):
    table = SkillRow
    document_model = Skill
    update_model = SkillUpdate
    uses_object_id = False

    async def find_by_name(self, user_id: str, name: str) -> Skill | None:
        """Return the user's skill of this name; a name is unique per user."""
        return await self._find_one(_owned_by(user_id), SkillRow.name == name)

    async def get_for_user(self, skill_id: str, user_id: str) -> Skill | None:
        return await self._fetch(skill_id, _owned_by(user_id))

    async def delete_for_user(self, skill_id: str, user_id: str) -> bool:
        return await self._remove(skill_id, _owned_by(user_id))

    async def list_for_user(self, user_id: str, *, enabled_only: bool = False) -> list[Skill]:
        """Return the user's skills under every target, newest first."""
        return await self._list(_owned_by(user_id), enabled_only=enabled_only)

    async def list_on(
        self, user_id: str, integration_id: str | None, *, enabled_only: bool = False
    ) -> list[Skill]:
        """Return the user's skills run under integration_id (None: the executor), newest first."""
        return await self._list(_owned_by(user_id), _on(integration_id), enabled_only=enabled_only)

    async def _list(self, *where: ColumnElement[bool], enabled_only: bool) -> list[Skill]:
        enabled = (SkillRow.enabled.is_(True),) if enabled_only else ()
        return await self._find(*where, *enabled, sort=_NEWEST_FIRST, limit=_LIST_LIMIT)

    async def for_agent(self, user_id: str, integration_id: str | None) -> list[Skill]:
        """Return enabled skills run under integration_id: the user's own plus shared system skills."""
        return await self._find(
            SkillRow.enabled.is_(True),
            _on(integration_id),
            or_(_owned_by(user_id), _owned_by(None)),
            sort=_NEWEST_FIRST,
            limit=_LIST_LIMIT,
        )

    async def set_enabled(self, user_id: str, skill_id: str, enabled: bool) -> bool:
        """Flip a skill's enabled flag; a toggle to the state it already has reports False."""
        updated = await self._update_one(
            SkillUpdate(enabled=enabled),
            self._identity_is(skill_id),
            _owned_by(user_id),
            SkillRow.enabled.is_not(enabled),
        )
        return updated is not None

    async def patch(self, user_id: str, skill_id: str, *, update: SkillUpdate) -> Skill | None:
        """Apply a metadata patch, stamping updated_at; None if no matching skill exists for the user."""
        return await self._apply_update(skill_id, update, _owned_by(user_id))


skill_repository = SkillsRepository()
