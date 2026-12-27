"""How many pages the statements of one call read, on tables big enough for that to matter.

The EXPLAIN index check (index_plans.py) runs on near-empty tables, so it sees a missing index but
not a plan that reads a whole table through one. Seed a table with rows the call has no use for,
then hold the pages it reads to a budget.
"""

from collections.abc import Awaitable, Callable
import json

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.index_plans import StatementRecorder

_READS = ("SELECT", "WITH")
#: Production's planner settings (PlanetScale PS-5). Its cheap random reads are what make walking an
#: index end to end look free, so on Postgres's defaults a plan that hurts there never shows.
_PRODUCTION_PLANNER = {
    "random_page_cost": "1.1",
    "effective_cache_size": "203MB",
    "work_mem": "2MB",
    "jit": "off",
}


async def seed(engine: AsyncEngine, *statements: str, **parameters: object) -> None:
    """Run bulk inserts, then give the planner the statistics production's autovacuum would."""
    async with engine.begin() as connection:
        for statement in statements:
            await connection.execute(text(statement), parameters)
    async with engine.connect() as connection:
        await connection.execution_options(isolation_level="AUTOCOMMIT")
        await connection.execute(text("VACUUM ANALYZE"))


async def pages_read(engine: AsyncEngine, call: Callable[[], Awaitable[object]]) -> int:
    """Run call, then return the 8 kB pages its reads touch, cached or not: what a cold cache fetches."""
    recorder = StatementRecorder()
    event.listen(engine.sync_engine, "before_cursor_execute", recorder)
    try:
        await call()
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", recorder)
    reads = [
        issued
        for issued in recorder.statements.values()
        if issued.sql.lstrip().upper().startswith(_READS)
    ]
    assert reads, "the call sent no read through app/db"
    pages = 0
    async with engine.connect() as connection:
        for setting, value in _PRODUCTION_PLANNER.items():
            await connection.execute(text(f"SET LOCAL {setting} = '{value}'"))
        for issued in reads:
            result = await connection.exec_driver_sql(
                f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {issued.sql}", issued.parameters
            )
            document = result.scalar_one()
            [explained] = json.loads(document) if isinstance(document, str) else document
            pages += (
                explained["Plan"]["Shared Hit Blocks"] + explained["Plan"]["Shared Read Blocks"]
            )
    return pages
