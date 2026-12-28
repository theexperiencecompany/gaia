"""The EXPLAIN index check flags a filter no index serves and passes one an index does."""

from __future__ import annotations

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.index_plans import (
    IssuedStatement,
    StatementRecorder,
    explain_unindexed,
    finder_name,
)

from app.db.repositories.integrations import integration_repository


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


async def test_a_statement_sent_twice_is_explained_once_but_each_execution_is_kept(
    pg_engine: AsyncEngine,
) -> None:
    recorder = StatementRecorder()
    event.listen(pg_engine.sync_engine, "before_cursor_execute", recorder)
    for name in ("a", "b"):
        await integration_repository.get_tools(name)
    event.remove(pg_engine.sync_engine, "before_cursor_execute", recorder)

    assert len(recorder.statements) == 1
    assert [tuple(issued.parameters) for issued in recorder.executions] == [("a",), ("b",)]


@pytest.mark.parametrize(
    "code_name",
    [
        "list_legacy_dm_sessions",
        "xǁBotSessionsRepositoryǁlist_legacy_dm_sessions__mutmut_orig",
        "xǁBotSessionsRepositoryǁlist_legacy_dm_sessions__mutmut_12",
        "x_list_legacy_dm_sessions__mutmut_orig",
    ],
)
def test_a_finder_keeps_its_name_under_mutation(code_name: str) -> None:
    """Under mutmut a finder ran as xǁClassǁname__mutmut_orig, so its exemption no longer matched."""
    assert finder_name(code_name) == "list_legacy_dm_sessions"
