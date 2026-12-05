"""SkillsRepository on real Postgres: the installed-skills registry, with system skills as NULL owners."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.agents.skills.models import Skill, SkillSource, SkillUpdate
from app.constants.vfs import SYSTEM_USER_ID
from app.db.repositories.errors import AlreadyExistsError
from app.db.repositories.skills import SkillsRepository

USER = "6812f0b3c9a14e2b7d5a9d01"
OTHER = "6812f0b3c9a14e2b7d5a9d02"

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture
async def repo(make_user: MakeUser) -> SkillsRepository:
    await make_user(USER)
    await make_user(OTHER)
    return SkillsRepository()


def _skill(**overrides: object) -> Skill:
    data: dict[str, object] = {
        "id": str(uuid.uuid4()),
        "user_id": USER,
        "name": f"skill-{uuid.uuid4().hex[:8]}",
        "description": "does a thing",
        "target": "executor",
        "vfs_path": "/skills/u1/x",
        "source": SkillSource.INLINE,
        "installed_at": datetime.now(UTC),
    }
    data.update(overrides)
    return Skill.model_validate(data)


async def _sql(engine: AsyncEngine, sql: str, **params: object) -> list[tuple[object, ...]]:
    async with engine.begin() as connection:
        result = await connection.execute(text(sql), params)
        return [tuple(row) for row in result.fetchall()] if result.returns_rows else []


class TestSkillsRepository:
    async def test_create_stores_every_field_and_reads_back_exactly_the_skill(
        self, repo, pg_engine
    ):
        sid = str(uuid.uuid4())
        skill = _skill(
            id=sid,
            name="alpha",
            license="MIT",
            compatibility="python 3.12",
            metadata={"author": "me"},
            allowed_tools=["gmail_send"],
            body_content="# Alpha",
            source_url="https://github.com/x/y",
            files=["SKILL.md", "run.py"],
        )

        created = await repo.create(skill)

        assert created.id == sid
        assert created.model_dump(exclude={"updated_at"}) == skill.model_dump(
            exclude={"updated_at"}
        )
        assert await repo.get_for_user(sid, USER) == created
        assert await _sql(
            pg_engine, "SELECT user_id, metadata, allowed_tools, files, source FROM skills"
        ) == [(USER, {"author": "me"}, ["gmail_send"], ["SKILL.md", "run.py"], "inline")]

    async def test_timestamps_are_datetimes_and_serialize_as_iso_strings(self, repo):
        created = await repo.create(_skill())

        assert isinstance(created.installed_at, datetime)
        assert isinstance(created.updated_at, datetime)
        dumped = created.model_dump(mode="json")
        assert dumped["installed_at"] == created.installed_at.isoformat()
        assert dumped["updated_at"] == created.updated_at.isoformat()

    async def test_a_system_skill_is_stored_with_no_owner_and_read_as_the_system_user(
        self, repo, pg_engine
    ):
        sid = str(uuid.uuid4())
        await repo.create(_skill(id=sid, user_id=SYSTEM_USER_ID, name="sys"))

        assert await _sql(pg_engine, "SELECT user_id FROM skills") == [(None,)]
        system = await repo.get_for_user(sid, SYSTEM_USER_ID)
        assert system is not None and system.user_id == SYSTEM_USER_ID
        assert await repo.find_by_name(SYSTEM_USER_ID, "sys") == system
        assert await repo.get_for_user(sid, USER) is None

    async def test_one_name_per_owner_and_target_counts_system_skills_too(self, repo):
        await repo.create(_skill(user_id=SYSTEM_USER_ID, name="dup"))

        with pytest.raises(AlreadyExistsError):
            await repo.create(_skill(user_id=SYSTEM_USER_ID, name="dup"))
        await repo.create(_skill(user_id=USER, name="dup"))

    async def test_find_by_name_and_target(self, repo):
        await repo.create(_skill(name="dup", target="executor"))
        assert await repo.find_by_name(USER, "dup") is not None
        assert await repo.find_by_name(USER, "dup", "gmail_agent") is None
        assert await repo.find_by_name(OTHER, "dup") is None

    async def test_for_agent_includes_system_and_excludes_disabled_newest_first(self, repo):
        now = datetime.now(UTC)
        mine = await repo.create(
            _skill(target="gmail_agent", name="mine", installed_at=now - timedelta(hours=1))
        )
        system = await repo.create(
            _skill(user_id=SYSTEM_USER_ID, target="gmail_agent", name="sys", installed_at=now)
        )
        await repo.create(_skill(target="gmail_agent", enabled=False, name="off"))
        await repo.create(_skill(user_id=OTHER, target="gmail_agent", name="theirs"))
        await repo.create(_skill(target="executor", name="elsewhere"))

        found = await repo.for_agent(USER, "gmail_agent")

        assert [s.id for s in found] == [system.id, mine.id]
        assert found[0].user_id == SYSTEM_USER_ID

    async def test_set_enabled_reports_change_and_noop(self, repo):
        sid = str(uuid.uuid4())
        await repo.create(_skill(id=sid, enabled=True))
        assert await repo.set_enabled(USER, sid, False) is True
        assert await repo.set_enabled(USER, sid, False) is False
        assert await repo.set_enabled(OTHER, sid, True) is False
        stored = await repo.get_for_user(sid, USER)
        assert stored is not None and stored.enabled is False

    async def test_patch_updates_the_set_fields_and_stamps_updated_at(self, repo):
        sid = str(uuid.uuid4())
        created = await repo.create(_skill(id=sid, description="old", metadata={"a": "1"}))

        updated = await repo.patch(
            USER,
            sid,
            update=SkillUpdate(description="new", target="gmail_agent", metadata={"b": "2"}),
        )

        assert updated is not None
        assert (updated.description, updated.target, updated.metadata) == (
            "new",
            "gmail_agent",
            {"b": "2"},
        )
        assert updated.name == created.name
        assert updated.updated_at > created.updated_at

    async def test_get_for_user_is_scoped(self, repo):
        """Owner scoping on the read path: no separate owner check exists upstream of this query."""
        sid = str(uuid.uuid4())
        await repo.create(_skill(id=sid))

        assert await repo.get_for_user(sid, OTHER) is None
        assert await repo.get_for_user(sid, USER) is not None

    async def test_patch_is_scoped(self, repo):
        """Owner scoping on the write path: unscoped, one user could rewrite another's skill instructions."""
        sid = str(uuid.uuid4())
        await repo.create(_skill(id=sid, description="mine"))

        assert await repo.patch(OTHER, sid, update=SkillUpdate(description="theirs")) is None

        untouched = await repo.get_for_user(sid, USER)
        assert untouched is not None
        assert untouched.description == "mine"

    async def test_list_for_user_is_scoped_filtered_and_newest_first(self, repo):
        now = datetime.now(UTC)
        older = await repo.create(_skill(installed_at=now - timedelta(hours=1)))
        newer = await repo.create(_skill(installed_at=now, target="gmail_agent"))
        off = await repo.create(_skill(installed_at=now - timedelta(hours=2), enabled=False))
        theirs = await repo.create(_skill(user_id=OTHER))

        assert [s.id for s in await repo.list_for_user(USER)] == [newer.id, older.id, off.id]
        assert [s.id for s in await repo.list_for_user(USER, target="gmail_agent")] == [newer.id]
        assert [s.id for s in await repo.list_for_user(USER, enabled_only=True)] == [
            newer.id,
            older.id,
        ]
        assert [s.id for s in await repo.list_for_user(OTHER)] == [theirs.id]

    async def test_delete_for_user_is_scoped(self, repo):
        sid = str(uuid.uuid4())
        await repo.create(_skill(id=sid))
        assert await repo.delete_for_user(sid, OTHER) is False
        assert await repo.delete_for_user(sid, USER) is True
        assert await repo.get_for_user(sid, USER) is None
