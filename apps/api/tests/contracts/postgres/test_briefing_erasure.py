"""Account erasure on real Postgres: the user's briefing rows are inventoried, then go with the users row."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.brief_schedule_helpers import make_schedule
from tests.briefing_factories import make_briefing_payload
from tests.contracts.postgres.conftest import MakeUser
from tests.helpers import ensure_postgres_conversation

from app.constants.briefing import BriefingBag, BriefItemSource
from app.db.repositories.briefing_state import briefing_state_repository
from app.db.repositories.briefings import briefing_repository
from app.db.repositories.pending_brief_items import pending_brief_items_repository
from app.db.repositories.scout_recipes import scout_recipes_repository
from app.db.repositories.scouts import scouts_repository
from app.models.brief_document_models import BriefingModel, EditionRender
from app.models.brief_models import PendingBriefItemDocument
from app.models.briefing_state_models import BriefingStateUpdate, ShuffleBag
from app.models.scout_models import ScoutDocument, ScoutRecipeDocument, ScoutStatus
from app.scripts.delete_user_account import (
    _delete_postgres_data,
    _failures,
    _Footprint,
    _pg_inventory,
)

GONE = "6812f0b3c9a14e2b7d5a9401"
KEPT = "6812f0b3c9a14e2b7d5a9402"
AT = datetime(2026, 11, 1, tzinfo=UTC)
#: Every table holding a user's brief rows, the child rows included.
_BRIEF_TABLES = {
    "briefings",
    "briefing_state",
    "pending_brief_items",
    "scouts",
    "scout_recipes",
    "scout_recipe_failures",
}


def _footprint(uid: str) -> _Footprint:
    return _Footprint(
        pg=MagicMock(),
        redis_client=MagicMock(),
        composio=MagicMock(),
        workos=MagicMock(),
        uid=uid,
        email=f"{uid}@example.com",
        platform_links={},
        conversation_ids=[],
        composio_accounts=[],
        sandbox_ids=[],
        workos_users=[],
        redis_keys=[],
        jfs_path=Path("/nonexistent"),
        link_snapshots=[],
        edition_keys=[],
    )


async def _brief_rows(user_id: str) -> None:
    await briefing_repository.upsert_briefing(
        BriefingModel(
            user_id=user_id,
            date=date(2026, 11, 1),
            payload=make_briefing_payload(),
            edition=EditionRender(key=f"edition-{user_id}"),
        )
    )
    await briefing_state_repository.upsert(
        user_id, BriefingStateUpdate(schedule=make_schedule(hour=6))
    )
    await briefing_state_repository.set_bag(
        user_id, BriefingBag.ARTWORK, ShuffleBag(order=["a", "b"], index=1)
    )
    await pending_brief_items_repository.create(
        PendingBriefItemDocument(
            user_id=user_id,
            source=BriefItemSource.WORKFLOW,
            source_id="wf-1",
            source_title="Digest",
            conversation_id=f"conv-{user_id}",
            text="held",
        )
    )
    own = await scout_recipes_repository.store(
        ScoutRecipeDocument(
            integration_id="linear", tool_fingerprint="fp", user_id=user_id, learned_at=AT
        )
    )
    await scout_recipes_repository.add_failed_user(own.id, user_id)
    await scouts_repository.replace(
        ScoutDocument(
            user_id=user_id,
            integration_id="linear",
            status=ScoutStatus.WATCHING,
            tool_fingerprint="fp",
            recipe_id=own.id,
            learned_at=AT,
        )
    )


async def test_erasure_takes_every_brief_row_of_the_user_and_spares_the_rest(
    make_user: MakeUser, pg_engine: AsyncEngine
) -> None:
    _failures.clear()
    for user_id in (GONE, KEPT):
        await make_user(user_id)
        await ensure_postgres_conversation(pg_engine, f"conv-{user_id}", user_id)
        await _brief_rows(user_id)
    shared = await scout_recipes_repository.store(
        ScoutRecipeDocument(integration_id="linear", tool_fingerprint="fp", learned_at=AT)
    )
    await scout_recipes_repository.add_failed_user(shared.id, GONE)
    kept_before = await _pg_inventory(KEPT)

    assert set(await _pg_inventory(GONE)) >= _BRIEF_TABLES
    assert await briefing_repository.edition_keys_of(GONE) == [f"edition-{GONE}"]
    await _delete_postgres_data(_footprint(GONE))

    assert _failures == []
    assert await _pg_inventory(GONE) == {}
    assert await briefing_state_repository.get(GONE) is None
    assert await briefing_repository.edition_keys_of(GONE) == []
    assert await _pg_inventory(KEPT) == kept_before
    assert (await briefing_state_repository.state_for(KEPT)).shuffle_bags != {}
    still_shared = await scout_recipes_repository.get(shared.id)
    assert still_shared is not None and still_shared.failed_user_ids == set()


pytestmark = pytest.mark.usefixtures("pg_engine")
