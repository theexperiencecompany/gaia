"""The EXPLAIN index check flags a filter no index serves and passes one an index does."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.index_plans import IssuedStatement, explain_unindexed


async def test_a_filter_on_an_unindexed_column_is_a_whole_table_read(
    pg_engine: AsyncEngine,
) -> None:
    issued = IssuedStatement("Probe.by_title", "SELECT id FROM workflows WHERE title = $1", ("x",))

    [scan] = await explain_unindexed(pg_engine, [issued])

    assert (scan.finder, scan.table, scan.node) == ("Probe.by_title", "workflows", "Seq Scan")


async def test_a_filter_an_index_leads_with_is_served(pg_engine: AsyncEngine) -> None:
    issued = IssuedStatement(
        "Probe.by_user",
        "SELECT id FROM workflows WHERE user_id = $1",
        ("6812f0b3c9a14e2b7d5a9a01",),
    )

    assert await explain_unindexed(pg_engine, [issued]) == []


async def test_a_partial_index_serves_the_filter_its_predicate_names(
    pg_engine: AsyncEngine,
) -> None:
    issued = IssuedStatement(
        "Probe.explore", "SELECT id FROM workflows WHERE is_explore IS TRUE", ()
    )

    assert await explain_unindexed(pg_engine, [issued]) == []
