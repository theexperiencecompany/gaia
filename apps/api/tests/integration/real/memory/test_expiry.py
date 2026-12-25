"""The nightly expiry sweep's queries, on real Postgres."""

from datetime import UTC, datetime, timedelta

import pytest

from app.constants.memory import AGENDA_CATEGORY_PATH, AGENDA_ITEM_TTL_DAYS
from app.memory import pg_store
from tests.integration.real.memory.store import fetch_memory_rows, seed_memories

pytestmark = pytest.mark.memory


async def test_an_agenda_item_without_an_expiry_gets_one_and_a_past_due_memory_is_forgotten(
    memory_user: str,
) -> None:
    """Regression: the first query crashed since the Postgres move, so no memory ever expired."""
    await seed_memories(
        memory_user,
        [
            {"content": "Call the dentist", "category": AGENDA_CATEGORY_PATH},
            {
                "content": "Parking spot is B12",
                "forget_after": datetime.now(UTC) - timedelta(days=1),
            },
        ],
    )

    await pg_store.backfill_agenda_expiry()
    await pg_store.sweep_expired_memories(memory_user)

    agenda, parking = sorted(await fetch_memory_rows(memory_user), key=lambda row: row.content)
    assert agenda.forget_after == agenda.created_at + timedelta(days=AGENDA_ITEM_TTL_DAYS)
    assert agenda.is_forgotten is False
    assert parking.is_forgotten is True
