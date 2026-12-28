"""Every filtered read app/db issues in the contract suite is served by an index.

pg_engine records each statement a repository (or a retention sweep or vector store) sends and,
when the test ends, EXPLAINs it with sequential scans disabled. Then the planner reads a whole
table only when no index can answer the filter, so a Seq Scan, or an index walked end to end with
the filter left over, names a finder with no supporting index whatever the row counts. An
unfiltered scan reads every row by design and is not judged.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import sys
from types import FrameType
from typing import cast

from greenlet import getcurrent, greenlet
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

_DB_LAYER = "/app/db/"
#: The wrappers repository decorators put around a finder (translation.py, cache.py, unit_of_work.py).
_DECORATOR_WRAPPERS = frozenset({"wrapper", "transaction", "attempt"})
_EXPLAINABLE = ("SELECT", "WITH", "UPDATE", "DELETE", "INSERT")
_INDEX_SCANS = frozenset({"Index Scan", "Index Only Scan"})
_WORD = re.compile(r"[a-z_][a-z0-9_]*")
#: The name mutmut runs a function under: x_name__mutmut_orig, or xǁClassǁname__mutmut_<n>.
_MUTMUT_NAME = re.compile(r"^x(?:ǁ[^ǁ]+ǁ|_)(?P<name>.+?)__mutmut_(?:orig|\d+)$")

#: Tables that stay a handful of rows, where reading all of them is the cheapest plan there is.
SMALL_TABLES: frozenset[str] = frozenset(
    {
        # Self-host member invites: one row per invite an instance admin sends.
        "auth_invites",
    }
)

#: Finders the check does not judge, each with why: a whole-table read by design, or a plan
#: that only near-empty tables produce.
UNJUDGED_FINDERS: Mapping[str, str] = {
    "AnalyticsGroundTruth.subscriptions_cancelled_between": "the reconcile script's monthly count",
    "BotSessionsRepository.list_legacy_dm_sessions": "the one-shot legacy DM merge script",
    "UserRepository.find_named_with_email": "the one-shot derived-name cleanup script",
    "SupportRequestsRepository.delete_for_requester": "account deletion, by id or email",
    "UsageDailyRepository.latest_active_days": "the one-shot last_active_at backfill",
    "WorkflowsRepository.replace_explore_templates": "the explore seed script",
    "memory_vectors.fill_short_vectors": "the one-shot release step that fills a new column",
    # Looking for the rows with no vector reads every row; test_read_volume.py budgets the pages.
    "memory_fill._memory_pages": "the hourly gap check over every live memory",
    "memory_fill._episode_pages": "the hourly gap check over every summarized day",
    "TodosRepository.page_lacking_vectors": "the hourly gap check over every todo",
    "FilesRepository.page_lacking_vectors": "the hourly gap check over every file",
    # Case-insensitive substring searches: no btree index answers '%term%'.
    "IntegrationsRepository.community_search": "substring search of public integration tools",
    "IntegrationsRepository.count_community_search": "substring search of public integration tools",
    "IntegrationsRepository.find_by_id_prefix_or_name": "case-insensitive id prefix or name",
    "WorkflowsRepository.find_public_matching": "regex search of public templates",
    "WorkflowsRepository.find_public_by_step_category": "regex search of public step categories",
    "WorkflowsRepository.count_public_by_step_category": "regex search of public step categories",
    # On empty tables the planner walks open todos instead of starting from
    # ix_todo_trigger_subscriptions_expires_at, which serves the sweep's filter.
    "TodosRepository.list_with_expired_subscriptions": "the trigger-expiry sweep's join order",
}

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
    """Name the outermost app/db function on the call stack (a repository finder), if any."""
    outermost: FrameType | None = None
    for frame in _stack():
        filename = frame.f_code.co_filename
        if _DB_LAYER in filename and frame.f_code.co_name not in _DECORATOR_WRAPPERS:
            outermost = frame
    if outermost is None:
        return None
    owner = outermost.f_locals.get("self")
    prefix = type(owner).__name__ if owner is not None else Path(outermost.f_code.co_filename).stem
    return f"{prefix}.{finder_name(outermost.f_code.co_name)}"


def finder_name(code_name: str) -> str:
    """Return the finder a code object belongs to, under the name mutmut renamed it from."""
    mutated = _MUTMUT_NAME.match(code_name)
    return mutated.group("name") if mutated else code_name


@dataclass
class StatementRecorder:
    """Collects the explainable statements repository methods send through one engine, each SQL once."""

    statements: dict[str, IssuedStatement] = field(default_factory=dict)
    #: Every one of them in order, repeats with their own parameters included.
    executions: list[IssuedStatement] = field(default_factory=list)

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
        if finder is not None:
            issued = IssuedStatement(finder, statement, parameters)
            self.statements.setdefault(statement, issued)
            self.executions.append(issued)


def _scan_nodes(
    plan: Mapping[str, object], merge_cond: str = ""
) -> Iterator[tuple[Mapping[str, object], str]]:
    """Yield every node with the merge condition of the merge join directly above it."""
    yield plan, merge_cond
    children = plan.get("Plans", [])
    if isinstance(children, list):
        for child in children:
            yield from _scan_nodes(
                cast("Mapping[str, object]", child), str(plan.get("Merge Cond", ""))
            )


@dataclass(frozen=True)
class IndexCatalog:
    """What the database's indexes can serve: partial indexes, and each table's leading columns."""

    partial: frozenset[str]
    leading: Mapping[str, frozenset[str]]

    def walk_is_judged(self, node: Mapping[str, object], predicate: str) -> bool:
        """Return whether an index walked with no condition means no index serves the filter.

        On near-empty tables the planner may walk a partial index, or any index, rather than
        descend one that matches; neither is a missing index when some index of the table
        leads with a column the filter names.
        """
        if node.get("Index Name") in self.partial:
            return False
        names = set(_WORD.findall(predicate))
        return not names & self.leading.get(str(node.get("Relation Name")), frozenset())

    def serves_join(self, table: str, merge_cond: str) -> bool:
        """Return whether a merge join walks this table's index for a key the index leads with."""
        return bool(set(_WORD.findall(merge_cond)) & self.leading.get(table, frozenset()))


def unindexed_scans(
    issued: IssuedStatement, plan: Mapping[str, object], catalog: IndexCatalog
) -> list[UnindexedScan]:
    """Return the plan's filtered whole-table reads outside SMALL_TABLES and UNJUDGED_FINDERS."""
    if issued.finder in UNJUDGED_FINDERS:
        return []
    found: list[UnindexedScan] = []
    for node, merge_cond in _scan_nodes(plan):
        kind = str(node.get("Node Type"))
        table = str(node.get("Relation Name"))
        predicate = node.get("Filter")
        if predicate is None or table in SMALL_TABLES:
            continue
        walked = kind in _INDEX_SCANS and "Index Cond" not in node
        if walked and catalog.serves_join(table, merge_cond):
            continue
        if kind == "Seq Scan" or (walked and catalog.walk_is_judged(node, str(predicate))):
            scan = kind if kind == "Seq Scan" else f"{kind} of {node.get('Index Name')}"
            found.append(UnindexedScan(issued.finder, table, scan, str(predicate), issued.sql))
    return found


async def _index_catalog(connection: AsyncConnection) -> IndexCatalog:
    partial = await connection.execute(
        text("SELECT indexrelid::regclass::text FROM pg_index WHERE indpred IS NOT NULL")
    )
    leading = await connection.execute(
        text(
            "SELECT i.indrelid::regclass::text, a.attname FROM pg_index i "
            "JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = i.indkey[0]"
        )
    )
    columns: dict[str, set[str]] = {}
    for table, column in leading:
        columns.setdefault(str(table), set()).add(str(column))
    return IndexCatalog(
        partial=frozenset(str(name) for name in partial.scalars()),
        leading={table: frozenset(names) for table, names in columns.items()},
    )


_CATALOG_CACHE: dict[str, IndexCatalog] = {}
_VERIFIED_PLANS: set[tuple[str, str, str, tuple[bool, ...]]] = set()


def _param_null_mask(parameters: object) -> tuple[bool, ...]:
    if isinstance(parameters, dict):
        return tuple(v is None for _, v in sorted(parameters.items()))
    if isinstance(parameters, (list, tuple)):
        return tuple(v is None for v in parameters)
    return ()


async def explain_unindexed(
    engine: AsyncEngine,
    statements: Sequence[IssuedStatement],
    *,
    cache_key: str = "",
) -> list[UnindexedScan]:
    """EXPLAIN each statement with sequential scans disabled; return every filtered whole-table read."""
    pending = (
        [
            issued
            for issued in statements
            if issued.finder not in UNJUDGED_FINDERS
            and (cache_key, issued.finder, issued.sql, _param_null_mask(issued.parameters))
            not in _VERIFIED_PLANS
        ]
        if cache_key
        else [issued for issued in statements if issued.finder not in UNJUDGED_FINDERS]
    )
    if not pending:
        return []
    found: list[UnindexedScan] = []
    async with engine.connect() as connection:
        # Nested loops only, as on large tables: a hash or merge join reads its inner side whole.
        for planner_method in ("enable_seqscan", "enable_hashjoin", "enable_mergejoin"):
            await connection.execute(text(f"SET {planner_method} = off"))
        catalog = _CATALOG_CACHE.get(cache_key) if cache_key else None
        if catalog is None:
            catalog = await _index_catalog(connection)
            if cache_key:
                _CATALOG_CACHE[cache_key] = catalog
        for issued in pending:
            result = await connection.exec_driver_sql(
                f"EXPLAIN (FORMAT JSON) {issued.sql}", issued.parameters
            )
            document = result.scalar_one()
            plans = json.loads(document) if isinstance(document, str) else document
            scans = unindexed_scans(issued, plans[0]["Plan"], catalog)
            if scans:
                found.extend(scans)
            elif cache_key:
                _VERIFIED_PLANS.add(
                    (cache_key, issued.finder, issued.sql, _param_null_mask(issued.parameters))
                )
    return found
