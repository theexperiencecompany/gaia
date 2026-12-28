"""The volume scan flags a query whose cost follows everyone's rows, and passes one that does not."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.index_plans import IssuedStatement
from tests.contracts.postgres.volume_scan import (
    ROWS,
    USERS,
    VOLUME_SCAN,
    VolumeScan,
    judge,
    volume_database,
)
from tests.helpers import create_test_engine

_BY_TITLE = "SELECT id FROM todos WHERE title = $1"


@pytest.fixture
async def volume() -> AsyncIterator[AsyncEngine]:
    engine = create_test_engine(await volume_database())
    yield engine
    await engine.dispose()


@pytest.fixture
def scan(volume: AsyncEngine) -> VolumeScan:
    """Return a scan that has judged nothing yet, over the filled tables."""
    return VolumeScan(VOLUME_SCAN.tables, sizes=VOLUME_SCAN.sizes)


async def _one(engine: AsyncEngine, sql: str) -> object:
    async with engine.connect() as connection:
        return await connection.scalar(text(sql))


async def test_a_filter_no_index_serves_is_costly(volume: AsyncEngine, scan: VolumeScan) -> None:
    [costly] = await scan.costly_reads(
        volume, [IssuedStatement("Probe.by_title", _BY_TITLE, ("no such title",))]
    )

    assert costly.reason == f"reads {ROWS} rows of todos to return 0"


async def test_a_users_own_rows_are_cheap_however_many_others_have(
    volume: AsyncEngine, scan: VolumeScan
) -> None:
    owner = await _one(volume, "SELECT user_id FROM todos LIMIT 1")
    held = await _one(volume, "SELECT count(*) FROM todos GROUP BY user_id LIMIT 1")
    mine = IssuedStatement("Probe.mine", "SELECT id FROM todos WHERE user_id = $1", (owner,))

    assert await scan.costly_reads(volume, [mine]) == []
    assert held == ROWS / USERS


async def test_a_query_inside_an_insert_is_judged(volume: AsyncEngine, scan: VolumeScan) -> None:
    copied = (
        "INSERT INTO instance_settings (key, value) VALUES"
        " ((SELECT id FROM todos WHERE title = 'no such title' UNION ALL SELECT 'a-key' LIMIT 1), '{}')"
    )
    plain = "INSERT INTO instance_settings (key, value) VALUES ('another-key', '{}')"

    [costly] = await scan.costly_reads(
        volume, [IssuedStatement("Probe.copy", copied, ()), IssuedStatement("Probe.add", plain, ())]
    )

    assert costly.finder == "Probe.copy"


async def test_a_page_of_results_is_not_costly(volume: AsyncEngine, scan: VolumeScan) -> None:
    page = IssuedStatement("Probe.page", "SELECT id FROM todos ORDER BY title LIMIT 100", ())

    assert await scan.costly_reads(volume, [page]) == []


@pytest.mark.parametrize(
    ("finder", "pages", "reason"),
    [
        pytest.param("Probe.gaps", 80, "reads 2000 rows of memories to return 0", id="whole table"),
        pytest.param(
            "Probe.gaps", 6000, "reads 6000 pages of tables that hold 60", id="a random page a row"
        ),
        pytest.param("memory_fill._memory_pages", 80, None, id="by design"),
    ],
)
def test_what_a_plan_that_finds_nothing_is_reported_for(
    finder: str, pages: int, reason: str | None
) -> None:
    plan = {
        "Node Type": "Index Scan",
        "Relation Name": "memories",
        "Actual Rows": 0,
        "Rows Removed by Filter": 2000,
        "Actual Loops": 1,
        "Shared Hit Blocks": pages,
        "Shared Read Blocks": 0,
    }

    costly = judge(IssuedStatement(finder, "SELECT 1", ()), plan, {"memories": (2000, 60)})

    assert (costly.reason if costly else None) == reason


async def test_a_retried_test_reports_the_same_query_again(
    volume: AsyncEngine, scan: VolumeScan
) -> None:
    """CI reruns a failed test: skipping what was seen once let the rerun pass."""
    issued = IssuedStatement("Probe.by_title", _BY_TITLE, ("x",))

    first = await scan.costly_reads(volume, [issued])

    assert await scan.costly_reads(volume, [issued]) == first != []


async def test_what_a_replay_writes_is_undone(volume: AsyncEngine, scan: VolumeScan) -> None:
    await scan.costly_reads(volume, [IssuedStatement("Probe.drop", "DELETE FROM todos", ())])

    assert await _one(volume, "SELECT count(*) FROM todos") == ROWS


async def test_a_child_row_has_its_parent(volume: AsyncEngine) -> None:
    orphans = (
        "SELECT count(*) FROM todo_embeddings e WHERE NOT EXISTS"
        " (SELECT 1 FROM todos t WHERE (t.id, t.user_id) = (e.todo_id, e.user_id))"
    )

    assert await _one(volume, orphans) == 0
