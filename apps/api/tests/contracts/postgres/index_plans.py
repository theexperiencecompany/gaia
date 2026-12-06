"""Every filtered read a repository issues in the contract suite is served by an index.

pg_engine records each statement a repository method sends and, when the test ends, EXPLAINs it
with sequential scans disabled. With them disabled the planner reads a whole table only when no
index can answer the filter, so a Seq Scan, or an index walked end to end with the predicate left
as a Filter, names a finder with no supporting index, whatever the row counts and statistics.
An unfiltered scan reads every row by design and is not judged.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
import json
import sys
from types import FrameType

from greenlet import getcurrent, greenlet
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

_REPOSITORIES = "/app/db/repositories/"
#: The wrappers repository decorators put around a finder (translation.py, cache.py).
_DECORATOR_WRAPPERS = frozenset({"wrapper"})
_EXPLAINABLE = ("SELECT", "WITH", "UPDATE", "DELETE", "INSERT")
_INDEX_SCANS = frozenset({"Index Scan", "Index Only Scan"})

#: Tables that stay a handful of rows, where reading all of them is the cheapest plan there is.
SMALL_TABLES: frozenset[str] = frozenset()

DriverParameters = Sequence[object] | Mapping[str, object]


@dataclass(frozen=True)
class IssuedStatement:
    """One statement a repository method sent, as the driver received it."""

    finder: str
    sql: str
    parameters: DriverParameters


@dataclass(frozen=True)
class UnindexedScan:
    """A filtered whole-table read in a finder's plan."""

    finder: str
    table: str
    node: str
    predicate: str
    sql: str

    def __str__(self) -> str:
        return (
            f"{self.finder}: {self.node} on {self.table} filtering {self.predicate}\n    {self.sql}"
        )


def _stack() -> Iterator[FrameType]:
    """Yield the caller's frames innermost first, then each parent greenlet's.

    SQLAlchemy's asyncio layer runs the driver call in a child greenlet, so the awaiting
    coroutines are on the parent greenlet's stack, not above the listener's frame.
    """
    frame: FrameType | None = sys._getframe(1)
    current: greenlet | None = getcurrent()
    while current is not None:
        while frame is not None:
            yield frame
            frame = frame.f_back
        current = current.parent
        frame = current.gr_frame if current is not None else None


def _repository_caller() -> str | None:
    """Name the outermost repository method on the call stack, if any."""
    outermost: FrameType | None = None
    for frame in _stack():
        filename = frame.f_code.co_filename
        if _REPOSITORIES in filename and frame.f_code.co_name not in _DECORATOR_WRAPPERS:
            outermost = frame
    if outermost is None:
        return None
    owner = outermost.f_locals.get("self")
    prefix = type(owner).__name__ if owner is not None else outermost.f_code.co_filename
    return f"{prefix}.{outermost.f_code.co_name}"


@dataclass
class StatementRecorder:
    """Collects the explainable statements repository methods send through one engine."""

    statements: dict[str, IssuedStatement] = field(default_factory=dict)

    def __call__(
        self,
        conn: Connection,
        cursor: object,
        statement: str,
        parameters: DriverParameters,
        context: object,
        executemany: bool,
    ) -> None:
        if executemany or not statement.lstrip().upper().startswith(_EXPLAINABLE):
            return
        finder = _repository_caller()
        if finder is not None and statement not in self.statements:
            self.statements[statement] = IssuedStatement(finder, statement, parameters)


def _scan_nodes(plan: Mapping[str, object]) -> Iterator[Mapping[str, object]]:
    yield plan
    children = plan.get("Plans", [])
    if isinstance(children, list):
        for child in children:
            yield from _scan_nodes(child)


def unindexed_scans(
    issued: IssuedStatement, plan: Mapping[str, object], partial_indexes: frozenset[str]
) -> list[UnindexedScan]:
    """Return the plan's filtered scans that read a whole table outside SMALL_TABLES.

    A partial index walked with no condition reads only the rows its predicate admits, which
    the planner prefers on near-empty tables over an index that does match, so it is not judged.
    """
    found: list[UnindexedScan] = []
    for node in _scan_nodes(plan):
        kind = str(node.get("Node Type"))
        table = str(node.get("Relation Name"))
        predicate = node.get("Filter")
        whole_index = (
            kind in _INDEX_SCANS
            and "Index Cond" not in node
            and node.get("Index Name") not in partial_indexes
        )
        whole_table = kind == "Seq Scan" or whole_index
        if whole_table and predicate is not None and table not in SMALL_TABLES:
            scan = kind if kind == "Seq Scan" else f"{kind} of {node.get('Index Name')}"
            found.append(UnindexedScan(issued.finder, table, scan, str(predicate), issued.sql))
    return found


async def explain_unindexed(
    engine: AsyncEngine, statements: Sequence[IssuedStatement]
) -> list[UnindexedScan]:
    """EXPLAIN each statement with sequential scans disabled; return every filtered whole-table read."""
    found: list[UnindexedScan] = []
    async with engine.connect() as connection:
        await connection.execute(text("SET enable_seqscan = off"))
        partial = await connection.execute(
            text("SELECT indexrelid::regclass::text FROM pg_index WHERE indpred IS NOT NULL")
        )
        partial_indexes = frozenset(str(name) for name in partial.scalars())
        for issued in statements:
            result = await connection.exec_driver_sql(
                f"EXPLAIN (FORMAT JSON) {issued.sql}", issued.parameters
            )
            document = result.scalar_one()
            plans = json.loads(document) if isinstance(document, str) else document
            found.extend(unindexed_scans(issued, plans[0]["Plan"], partial_indexes))
    return found
