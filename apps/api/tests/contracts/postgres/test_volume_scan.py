"""The volume scan flags a query whose cost follows everyone's rows, and passes one that does not."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.index_plans import IssuedStatement
from tests.contracts.postgres.volume_scan import COPIES, VolumeScan

from app.db.tables import metadata
from shared.py.ids import new_object_id


@pytest.fixture
def scan() -> VolumeScan:
    return VolumeScan({table.name: table for table in metadata.sorted_tables})


@pytest.fixture
async def owner(pg_engine: AsyncEngine, make_user: MakeUser) -> str:
    """Return a user with one todo: the row the scan copies."""
    user = await make_user(new_object_id())
    async with pg_engine.begin() as connection:
        await connection.execute(
            text("INSERT INTO todos (id, user_id, title) VALUES (:id, :user, 'milk')"),
            {"id": new_object_id(), "user": user},
        )
    return user


async def test_a_filter_on_a_column_everyone_shares_is_costly(
    pg_engine: AsyncEngine, owner: str, scan: VolumeScan
) -> None:
    issued = IssuedStatement(
        "Probe.by_title", "SELECT id FROM todos WHERE title = $1", ("no such title",)
    )

    [costly] = await scan.costly_reads(pg_engine, [issued])

    assert costly.reason == f"reads {COPIES + 1} rows of todos to return 0"


async def test_a_retried_test_reports_the_same_query_again(
    pg_engine: AsyncEngine, owner: str, scan: VolumeScan
) -> None:
    """CI reruns a failed test: the scan once skipped what it had seen, so the rerun passed."""
    issued = IssuedStatement("Probe.by_title", "SELECT id FROM todos WHERE title = $1", ("x",))

    first = await scan.costly_reads(pg_engine, [issued])

    assert await scan.costly_reads(pg_engine, [issued]) == first != []


async def test_a_users_own_rows_are_cheap_however_many_others_have(
    pg_engine: AsyncEngine, owner: str, scan: VolumeScan
) -> None:
    issued = IssuedStatement("Probe.mine", "SELECT id FROM todos WHERE user_id = $1", (owner,))

    assert await scan.costly_reads(pg_engine, [issued]) == []
    assert issued.sql in scan.judged


async def test_a_walk_in_id_order_that_finds_nothing_is_costly(
    pg_engine: AsyncEngine, owner: str, scan: VolumeScan
) -> None:
    """The hourly gap checks' old shape: an index served it, so the index check passed it."""
    issued = IssuedStatement(
        "Probe.gaps", "SELECT id FROM todos WHERE vfs_path IS NOT NULL ORDER BY id LIMIT 10", ()
    )

    assert len(await scan.costly_reads(pg_engine, [issued])) == 1


async def test_a_finder_allowed_to_read_everything_is_not_reported(
    pg_engine: AsyncEngine, owner: str, scan: VolumeScan
) -> None:
    issued = IssuedStatement(
        "TodosRepository.page_lacking_vectors",
        "SELECT count(*) FROM todos WHERE title = $1",
        ("x",),
    )

    assert await scan.costly_reads(pg_engine, [issued]) == []


async def test_a_statement_waits_for_a_test_that_can_fill_its_tables(
    pg_engine: AsyncEngine, make_user: MakeUser, scan: VolumeScan
) -> None:
    await make_user(new_object_id())
    issued = IssuedStatement("Probe.by_title", "SELECT id FROM todos WHERE title = $1", ("x",))

    assert await scan.costly_reads(pg_engine, [issued]) == []
    assert issued.sql not in scan.judged


async def test_the_scan_leaves_the_database_as_it_found_it(
    pg_engine: AsyncEngine, owner: str, scan: VolumeScan
) -> None:
    issued = IssuedStatement("Probe.drop", "DELETE FROM todos WHERE user_id = $1", (owner,))

    await scan.costly_reads(pg_engine, [issued])

    async with pg_engine.connect() as connection:
        assert await connection.scalar(text("SELECT count(*) FROM todos")) == 1
