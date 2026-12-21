"""The conversation head's stored state, read by SQL, surfaces as generated columns."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.usefixtures("pg_engine")

_READ = text(
    "SELECT comms, has_unsettled_waking, has_work, awaiting_approval"
    " FROM conversations WHERE conversation_id = :id"
)


async def _flags(engine: AsyncEngine, conversation: str, state: dict[str, object] | None):
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE conversations SET state = CAST(:state AS jsonb) WHERE conversation_id = :id"
            ),
            {"id": conversation, "state": None if state is None else json.dumps(state)},
        )
        row = (await connection.execute(_READ, {"id": conversation})).one()
    return tuple(row)


async def test_a_head_with_no_state_is_idle_of_everything(
    pg_engine: AsyncEngine, conversation: str
) -> None:
    assert await _flags(pg_engine, conversation, None) == (None, False, False, False)


async def test_unsettled_inputs_and_live_work_set_their_flags(
    pg_engine: AsyncEngine, conversation: str
) -> None:
    state: dict[str, object] = {
        "comms": "thinking",
        "unsettled_waking": [3],
        "work": [{"pending_approvals": []}],
    }

    assert await _flags(pg_engine, conversation, state) == ("thinking", True, True, False)


async def test_a_pending_approval_on_live_work_awaits_the_user(
    pg_engine: AsyncEngine, conversation: str
) -> None:
    state: dict[str, object] = {
        "comms": "idle",
        "unsettled_waking": [],
        "work": [{"pending_approvals": ["a1"]}],
    }

    assert await _flags(pg_engine, conversation, state) == ("idle", False, True, True)
