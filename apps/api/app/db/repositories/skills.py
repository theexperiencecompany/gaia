"""Repository for the skills table: the installed-skills registry.

Global, keyed by a caller-minted UUID. A system skill, shared by every user, has a NULL owner
row; this repository is the one place that maps NULL to and from SYSTEM_USER_ID, so a Skill
always names its owner.
"""

from sqlalchemy import ColumnElement, or_
from sqlalchemy.engine import RowMapping

from app.agents.skills.models import Skill, SkillUpdate
from app.constants.vfs import SYSTEM_USER_ID
from app.db.repositories.postgres_base import DESCENDING, PostgresRepository
from app.db.tables.automation import SkillRow

_NEWEST_FIRST = [("installed_at", DESCENDING)]
_LIST_LIMIT = 500


def _owned_by(user_id: str) -> ColumnElement[bool]:
    if user_id == SYSTEM_USER_ID:
        return SkillRow.user_id.is_(None)
    return SkillRow.user_id == user_id


class SkillsRepository(PostgresRepository[Skill, SkillUpdate]):
    table = SkillRow
    document_model = Skill
    update_model = SkillUpdate
    uses_object_id = False

    def _row_values(self, doc: Skill) -> dict[str, object]:
        values = super()._row_values(doc)
        if doc.user_id == SYSTEM_USER_ID:
            values["user_id"] = None
        return values

    def _to_model(self, row: RowMapping) -> Skill:
        values = {name: row[self._column(name)] for name in Skill.model_fields}
        if values["user_id"] is None:
            values["user_id"] = SYSTEM_USER_ID
        return Skill.model_validate(values)

    async def find_by_name(
        self, user_id: str, name: str, target: str | None = None
    ) -> Skill | None:
        where = [_owned_by(user_id), SkillRow.name == name]
        if target:
            where.append(SkillRow.target == target)
        return await self._find_one(*where)

    async def get_for_user(self, skill_id: str, user_id: str) -> Skill | None:
        return await self._fetch(skill_id, _owned_by(user_id))

    async def delete_for_user(self, skill_id: str, user_id: str) -> bool:
        return await self._remove(skill_id, _owned_by(user_id))

    async def list_for_user(
        self, user_id: str, *, target: str | None = None, enabled_only: bool = False
    ) -> list[Skill]:
        where = [_owned_by(user_id)]
        if target:
            where.append(SkillRow.target == target)
        if enabled_only:
            where.append(SkillRow.enabled.is_(True))
        return await self._find(*where, sort=_NEWEST_FIRST, limit=_LIST_LIMIT)

    async def for_agent(self, user_id: str, agent_name: str) -> list[Skill]:
        """Return enabled skills targeting agent_name: the user's own plus shared system skills."""
        return await self._find(
            SkillRow.enabled.is_(True),
            SkillRow.target == agent_name,
            or_(_owned_by(user_id), _owned_by(SYSTEM_USER_ID)),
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
