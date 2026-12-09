"""UserInstructionsRepository on real Postgres: one record per user and scope, revision-guarded."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser

from app.db.repositories.user_instructions import UserInstructionsRepository
from app.models.user_instructions_models import InstructionsEditor

OWNER = "6812f0b3c9a14e2b7d5a9111"
OTHER = "6812f0b3c9a14e2b7d5a9112"
INTRUDER = "6812f0b3c9a14e2b7d5a9113"


@pytest.fixture
async def repo(make_user: MakeUser) -> UserInstructionsRepository:
    await make_user(OWNER)
    await make_user(OTHER)
    return UserInstructionsRepository()


def _user() -> str:
    return OWNER


class TestUserInstructionsRepository:
    async def test_unconditional_write_creates_then_replaces_and_bumps_revision(self, repo):
        user = _user()
        created = await repo.write(
            user,
            "global",
            content="reply in Spanish",
            updated_by=InstructionsEditor.USER,
            expected_revision=None,
        )
        assert created is not None
        assert (created.content, created.revision) == ("reply in Spanish", 1)
        assert created.updated_by is InstructionsEditor.USER
        assert isinstance(created.id, str) and len(created.id) == 24
        assert created.updated_at is not None

        replaced = await repo.write(
            user,
            "global",
            content="be brief",
            updated_by=InstructionsEditor.AGENT,
            expected_revision=None,
        )
        assert replaced is not None
        assert (replaced.content, replaced.revision) == ("be brief", 2)
        assert replaced.updated_by is InstructionsEditor.AGENT
        assert replaced.id == created.id

    async def test_matching_revision_writes(self, repo):
        user = _user()
        await repo.write(
            user, "slack", content="a", updated_by=InstructionsEditor.USER, expected_revision=0
        )
        saved = await repo.write(
            user, "slack", content="b", updated_by=InstructionsEditor.USER, expected_revision=1
        )
        assert saved is not None
        assert (saved.content, saved.revision) == ("b", 2)

    async def test_a_revision_guarded_write_leaves_the_users_other_scopes_alone(self, repo):
        for scope in ("slack", "linear"):
            await repo.write(
                OWNER,
                scope,
                content="a",
                updated_by=InstructionsEditor.USER,
                expected_revision=None,
            )

        await repo.write(
            OWNER, "slack", content="b", updated_by=InstructionsEditor.USER, expected_revision=1
        )

        kept = await repo.get_record(OWNER, "linear")
        assert kept is not None and (kept.content, kept.revision) == ("a", 1)

    async def test_stale_revision_is_refused_and_leaves_record_untouched(self, repo):
        user = _user()
        await repo.write(
            user, "slack", content="a", updated_by=InstructionsEditor.USER, expected_revision=0
        )
        await repo.write(
            user, "slack", content="b", updated_by=InstructionsEditor.AGENT, expected_revision=None
        )

        refused = await repo.write(
            user, "slack", content="stale", updated_by=InstructionsEditor.USER, expected_revision=1
        )
        assert refused is None
        current = await repo.get_record(user, "slack")
        assert current is not None
        assert (current.content, current.revision) == ("b", 2)

    async def test_claiming_an_unwritten_scope_that_exists_is_refused(
        self, repo, pg_engine: AsyncEngine
    ):
        user = _user()
        await repo.write(
            user, "global", content="a", updated_by=InstructionsEditor.AGENT, expected_revision=None
        )

        refused = await repo.write(
            user, "global", content="mine", updated_by=InstructionsEditor.USER, expected_revision=0
        )
        assert refused is None
        async with pg_engine.connect() as connection:
            counted = await connection.execute(
                text("SELECT count(*) FROM user_instructions WHERE user_id = :u"), {"u": user}
            )
            assert counted.scalar_one() == 1

    async def test_get_record_is_user_and_scope_scoped(self, repo):
        await repo.write(
            OWNER,
            "linear",
            content="x",
            updated_by=InstructionsEditor.USER,
            expected_revision=None,
        )
        assert await repo.get_record(OWNER, "linear") is not None
        assert await repo.get_record(INTRUDER, "linear") is None
        assert await repo.get_record(OWNER, "global") is None

    async def test_all_nonempty_excludes_empty_and_other_users(self, repo):
        user = _user()
        await repo.write(
            user,
            "global",
            content="keep",
            updated_by=InstructionsEditor.USER,
            expected_revision=None,
        )
        await repo.write(
            user, "github", content="", updated_by=InstructionsEditor.USER, expected_revision=None
        )
        await repo.write(
            OTHER,
            "slack",
            content="theirs",
            updated_by=InstructionsEditor.USER,
            expected_revision=None,
        )

        records = await repo.all_nonempty(user)
        assert {(r.scope, r.content) for r in records} == {("global", "keep")}

    async def test_an_integrations_instructions_are_deleted_with_it(
        self, repo, make_integration: MakeIntegration, pg_engine: AsyncEngine
    ):
        await make_integration("crm-123")
        await repo.write(
            OWNER,
            "crm-123",
            content="x",
            updated_by=InstructionsEditor.USER,
            expected_revision=None,
        )

        async with pg_engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM integrations WHERE integration_id = 'crm-123'")
            )

        assert await repo.get_record(OWNER, "crm-123") is None
