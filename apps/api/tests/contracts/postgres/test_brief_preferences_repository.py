"""BriefPreferencesRepository on real Postgres: a user removes only a rule they hold."""

from __future__ import annotations

import pytest
from tests.contracts.postgres.conftest import MakeUser

from app.db.repositories.brief_preferences import BriefPreferencesRepository
from app.models.brief_preference_models import BriefAppPreferenceDocument, BriefPreferenceKind

OWNER = "6812f0b3c9a14e2b7d5a9401"
SOMEONE_ELSE = "6812f0b3c9a14e2b7d5a9402"


@pytest.fixture
async def rules(make_user: MakeUser) -> BriefPreferencesRepository:
    for user_id in (OWNER, SOMEONE_ELSE):
        await make_user(user_id)
    return BriefPreferencesRepository()


async def _stored(rules: BriefPreferencesRepository, user_id: str) -> BriefAppPreferenceDocument:
    return await rules.create(
        BriefAppPreferenceDocument(
            user_id=user_id, integration_id="slack", kind=BriefPreferenceKind.ONLY, rule="DMs"
        )
    )


async def test_a_users_rule_is_removed_by_its_id_and_no_other(
    rules: BriefPreferencesRepository,
) -> None:
    stored = await _stored(rules, OWNER)
    kept = await _stored(rules, OWNER)
    assert stored.id is not None

    assert await rules.remove(OWNER, stored.id) is True
    assert [r.id for r in await rules.list_for_user(OWNER)] == [kept.id]


async def test_another_users_rule_is_never_removed(rules: BriefPreferencesRepository) -> None:
    theirs = await _stored(rules, SOMEONE_ELSE)
    assert theirs.id is not None

    assert await rules.remove(OWNER, theirs.id) is False
    assert [r.id for r in await rules.list_for_user(SOMEONE_ELSE)] == [theirs.id]
