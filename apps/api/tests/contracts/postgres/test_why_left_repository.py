"""WhyLeftRepository on real Postgres: one link per user, and the first answer is the one kept."""

import pytest
from tests.contracts.postgres.conftest import MakeUser

from app.db.repositories.why_left import WhyLeftRepository
from shared.py.analytics.catalog.onboarding import WhyLeftReason

USER = "6812f0b3c9a14e2b7d5a91cc"
OTHER = "6812f0b3c9a14e2b7d5a91cd"

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture
async def repo(make_user: MakeUser) -> WhyLeftRepository:
    for user in (USER, OTHER):
        await make_user(user)
    return WhyLeftRepository()


async def test_a_user_keeps_one_link_and_no_two_users_share_one(repo: WhyLeftRepository) -> None:
    token = await repo.token_for(USER)

    assert await repo.token_for(USER) == token
    assert await repo.token_for(OTHER) != token
    stored = await repo.get_by_token(token)
    assert stored is not None and (stored.user_id, stored.reason) == (USER, None)


async def test_only_the_first_answer_is_kept(repo: WhyLeftRepository) -> None:
    token = await repo.token_for(USER)

    assert await repo.record_answer(token, WhyLeftReason.TOO_EXPENSIVE) == USER
    assert await repo.record_answer(token, WhyLeftReason.JUST_LOOKING) is None
    stored = await repo.get_by_token(token)
    assert stored is not None and stored.reason is WhyLeftReason.TOO_EXPENSIVE
    assert await repo.record_answer("unknown", WhyLeftReason.JUST_LOOKING) is None
