"""Replay every statement the contract suite sends on a database where every table is full.

The volume database holds generated rows of every table, the same ones on every run: each state a
column can be in, a parent for each child, and 100 users who own ten rows apiece. A statement
that reads most of a table to return almost nothing, or reads more pages than its tables have,
costs more with every user GAIA gains.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
import functools
import json
import os
import re
import threading
from typing import cast

from sqlalchemy import Row, Table, func, literal_column, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from tests.contracts.postgres.index_plans import IssuedStatement
from tests.contracts.postgres.read_volume import PRODUCTION_PLANNER
from tests.helpers import create_test_engine, recreate_migrated_database, worker_database_url

from app.constants.memory import HOSTED_EMBEDDING_MODEL, PASSAGE_VECTOR_DIMS
from app.db.tables import metadata

#: Every worker holds a copy in the test server's 2 GB of memory.
ROWS = 1000
USERS = 100
#: A read that returns this many rows was asked for a page of them, and stops there.
FULL_PAGE = 50
#: Finders, or whole repositories, whose work is to read a whole table, each with who waits for it.
READS_BY_DESIGN: Mapping[str, str] = {
    # Nobody waits: scripts, and jobs that run once a day or less often than they take.
    "AnalyticsGroundTruth": "the reconcile script and the nightly product totals",
    "LLMCallsRepository.before_recorder": "the one-shot cost backfill",
    "LLMCallsRepository.rank_thresholds": "the daily badge ranks, over every user's calls",
    "BotSessionsRepository.list_legacy_dm_sessions": "the one-shot legacy DM merge script",
    "WorkflowExecutionsRepository.find_calling_since": "the playbook corpus script",
    "UserIntegrationsRepository.list_unverified": "the daily check of every connection",
    "RemindersRepository.clear_cutoffs_set_at_creation": "a one-shot release step",
    "RemindersRepository.delete_finished_before": "the nightly cleanup",
    "TodosRepository.distinct_users_with_active_subscription": "the calendar re-register script",
    "WorkflowsRepository.replace_explore_templates": "the explore seed script",
    "memory_patterns.users_with_new_memories": "the nightly pattern learner",
    "memory_vectors.fill_short_vectors": "a one-shot release step",
    # The hourly checks for rows with no vector; test_read_volume.py holds their pages to a budget.
    "FilesRepository.page_lacking_vectors": "the hourly gap check",
    "TodosRepository.page_lacking_vectors": "the hourly gap check",
    "memory_chats.unindexed_chats": "the hourly gap check",
    "memory_fill": "the hourly gap checks",
    # Sweeps for work a crash left half done: few rows are ever in the state they look for.
    "ApprovalLedgerRepository.list_stale_deliveries": "the approval recovery sweep",
    "ApprovalLedgerRepository.list_stalled_executing": "the approval recovery sweep",
    "BotSessionsRepository.list_owed": "what a bot still owes, when it connects",
    "RemindersRepository.find_stale_executing": "the reminder recovery sweep",
    "UserRepository.find_undelivered_signup_ids": "the hourly sweep over recent sign-ups",
    # One user's own vectors; test_read_volume.py holds the search to a budget.
    "memory_vectors.nearest_memories": "a user's memory search",
    # Account deletion: an address may be in any row, and one account is deleted at a time.
    "AccountDeletionsRepository.claim_due": "the hourly erasure, over accounts waiting for it",
    "DeletedAccountSummariesRepository.accounts_sharing": "one count for each deleted account",
    "OutboxRepository.delete_emails_naming": "erases one account's emails",
    "OutboxRepository.email_keys_naming": "erases one account's emails",
    "SupportRequestsRepository.delete_for_requester": "erases one account's requests",
    # An operator's page or a broadcast send.
    "AudienceRepository.count_people": "a broadcast's audience count",
    "BroadcastRepository.list_newest": "the operator's list of broadcasts",
    "OutboxRepository.emails_using_day": "the day's email allowance, before a broadcast batch",
    # Totals over tables with a row per plan, setting or public template, or cached for a day.
    "InstanceSettingsRepository.count": "a handful of settings",
    "PlansRepository.count": "a handful of plans",
    "ProcessedWebhooksRepository.count": "a test's own count",
    "UserRepository.count_created_before": "the sign-up number of a new user",
    "WorkflowsRepository.count": "what the explore seed script reports",
    "WorkflowsRepository.count_community": "the size of the public library",
    "WorkflowsRepository.count_explore": "the size of the public library",
    "WorkflowsRepository.count_public_by_step_category": "the size of a public category",
    "IntegrationsRepository.community_search": "a substring search of public apps",
    "IntegrationsRepository.count_community_search": "a substring search of public apps",
    "IntegrationsRepository.get_public_by_id_prefix": "an old link's app, by the start of its id",
    "WorkflowsRepository.find_explore": "the public library, ranked by its runs",
    "WorkflowsRepository.find_public_by_step_category": "a pattern search of public workflows",
    "WorkflowsRepository.find_public_matching": "a pattern search of public workflows",
    "IntegrationsRepository.all_with_tools": "every app's tools, cached for a day",
    "WorkflowsRepository.public_step_categories": "the public library's categories, cached for six hours",
}
#: An insert of literal values reads only its own keys; one with a query inside reads what that does.
_PLAIN_INSERT = re.compile(r"\s*INSERT INTO (?!.*\bSELECT\b)", re.IGNORECASE | re.DOTALL)
_WORD = re.compile(r"\w+")

# Rows stand alone here: no triggers or foreign keys run, and a check would refuse made-up words.
# The vectors are all alike, so compressed they take next to nothing.
_LOOSEN = """
DO $$ DECLARE c record; BEGIN
  FOR c IN SELECT conrelid::regclass AS tab, conname FROM pg_constraint
           WHERE connamespace = 'public'::regnamespace AND contype IN ('f', 'c') AND conrelid <> 0
           ORDER BY contype DESC
  LOOP EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I', c.tab, c.conname); END LOOP;
  FOR c IN SELECT conrelid::regclass AS tab, conname, pg_get_indexdef(conindid) AS def
           FROM pg_constraint
           WHERE connamespace = 'public'::regnamespace AND contype = 'u' AND condeferrable
  LOOP
    EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I', c.tab, c.conname);
    EXECUTE replace(c.def, 'CREATE UNIQUE INDEX', 'CREATE INDEX');
  END LOOP;
  FOR c IN SELECT attrelid::regclass AS tab, attname FROM pg_attribute
           JOIN pg_class ON pg_class.oid = attrelid
           WHERE relnamespace = 'public'::regnamespace AND attgenerated <> '' AND attnotnull
  LOOP EXECUTE format('ALTER TABLE %s ALTER COLUMN %I DROP NOT NULL', c.tab, c.attname); END LOOP;
  FOR c IN SELECT attrelid::regclass AS tab, attname FROM pg_attribute
           JOIN pg_class ON pg_class.oid = attrelid
           WHERE relnamespace = 'public'::regnamespace AND relkind = 'r' AND atttypid = 'vector'::regtype
  LOOP EXECUTE format('ALTER TABLE %s ALTER COLUMN %I SET STORAGE EXTENDED', c.tab, c.attname); END LOOP;
END $$
"""
_COLUMNS = r"""
SELECT c.relname AS table_name, a.attname AS name, format_type(a.atttypid, NULL) AS type,
       NOT a.attnotnull AS nullable,
       EXISTS (SELECT 1 FROM pg_index i WHERE i.indrelid = c.oid AND i.indisunique
               AND i.indnatts = 1 AND a.attnum = ANY(i.indkey)) AS is_unique,
       EXISTS (SELECT 1 FROM pg_index i WHERE i.indrelid = c.oid AND i.indisunique
               AND i.indpred IS NULL AND a.attnum = ANY(i.indkey)) AS in_key,
       (SELECT f.confrelid::regclass::text || '.' || p.attname FROM pg_constraint f
        JOIN pg_attribute p ON p.attrelid = f.confrelid
             AND p.attnum = f.confkey[array_position(f.conkey, a.attnum)]
        WHERE f.conrelid = c.oid AND f.contype = 'f' AND a.attnum = ANY(f.conkey)
        ORDER BY cardinality(f.conkey), f.conname LIMIT 1) AS parent,
       (SELECT pg_get_constraintdef(k.oid) FROM pg_constraint k
        WHERE k.conrelid = c.oid AND k.contype = 'c' AND k.conkey = ARRAY[a.attnum]
          AND pg_get_constraintdef(k.oid) ~ '(ANY \(|= '')' LIMIT 1) AS closed_set
FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r' AND a.attnum > 0
  AND NOT a.attisdropped AND a.attgenerated = '' AND a.attidentity = ''
  AND pg_get_serial_sequence(quote_ident(c.relname), a.attname) IS NULL
ORDER BY c.relname, a.attnum
"""

#: The documents that are lists: an index counts their members.
_LISTS = frozenset({"tool_data", "trace"})

_OTHER_MODEL = "different vector dimensions"

_Column = Row[tuple[object, ...]]


@dataclass(frozen=True)
class CostlyRead:
    """A statement whose cost follows the size of the tables, not what it was asked for."""

    finder: str
    reason: str
    sql: str

    def __str__(self) -> str:
        return f"{self.finder}: {self.reason}\n    {' '.join(self.sql.split())[:400]}"


def _root(name: str, parents: Mapping[str, str]) -> str:
    """Follow a key to the table that mints it, so a child and its parent hold the same value."""
    while (parent := parents.get(name)) and parent != name:
        name = parent
    return name


def _value(column: _Column, parents: Mapping[str, str]) -> str:
    """Return the SQL value of a column in row n: the same on every run, and in every state it can be."""
    name = f"{column.table_name}.{column.name}"
    root = _root(name, parents)
    bucket = f"abs(hashtext('{name}' || n))"
    if parents.get(name, "").split(".")[0] == column.table_name:
        return "NULL"
    owner = root == "users.id" and not column.is_unique
    minted = f"md5('{root}' || {f'(n % {USERS} + 1)' if owner else 'n'})"
    names_someone = (
        name in parents
        or column.is_unique
        or (column.in_key and column.name != "model")
        or str(column.name).endswith(("_id", "_ids", "_hash"))
    )
    members = re.findall(r"'([^']*)'", str(column.closed_set or ""))
    if members:
        options = ", ".join(f"'{member}'" for member in members)
        value = f"(ARRAY[{options}])[{bucket} % {len(members)} + 1]"
        if str(column.type).endswith("[]"):
            value = f"ARRAY[{value}]"
    else:
        value = _by_type(str(column.name), str(column.type), minted, bucket, key=names_someone)
    # A third of an optional column is empty.
    return f"CASE WHEN {bucket} % 3 > 0 THEN {value} END" if column.nullable else value


def _by_type(name: str, kind: str, minted: str, bucket: str, *, key: bool) -> str:
    text_value = f"left({minted}, 24)" if key else f"'v' || {bucket} % 20"
    values = {
        "text": f"'{HOSTED_EMBEDDING_MODEL.name}'" if name == "model" else text_value,
        "text[]": f"ARRAY[{text_value}]",
        "uuid": f"{minted}::uuid",
        "boolean": f"{bucket} % 2 = 0",
        "jsonb": "'[]'::jsonb" if name in _LISTS else "'{}'::jsonb",
        "date": f"current_date + ({ROWS} / 2 - n) / 24",
        "timestamp with time zone": f"now() + ({ROWS} / 2 - n) * interval '1 hour'",
        "vector": f"array_fill(0.1::real, ARRAY[{HOSTED_EMBEDDING_MODEL.dims}])::vector",
        "halfvec": f"array_fill(0.1::real, ARRAY[{PASSAGE_VECTOR_DIMS}])::halfvec",
        "bytea": "''::bytea",
    }
    return values.get(kind, "n" if key else f"{bucket} % 10")


def _nodes(plan: Mapping[str, object]) -> Iterator[Mapping[str, object]]:
    yield plan
    for child in cast("list[Mapping[str, object]]", plan.get("Plans", [])):
        yield from _nodes(child)


def _number(node: Mapping[str, object], key: str) -> float:
    return float(cast("float", node.get(key, 0)))


def judge(
    issued: IssuedStatement, plan: Mapping[str, object], sizes: Mapping[str, tuple[int, int]]
) -> CostlyRead | None:
    """Return what makes the replayed plan costly, given each full table's (rows, pages)."""
    returned = _number(plan, "Actual Rows")
    if plan.get("Node Type") == "ModifyTable":
        returned = max((_number(n, "Actual Rows") for n in _nodes(plan)), default=0)
    read: dict[str, float] = {}
    for node in _nodes(plan):
        table = str(node.get("Relation Name"))
        if table in sizes and "Scan" in str(node.get("Node Type")):
            rows = _number(node, "Actual Rows") + _number(node, "Rows Removed by Filter")
            read[table] = read.get(table, 0) + rows * _number(node, "Actual Loops")
    if not read or returned >= FULL_PAGE:
        return None
    if {issued.finder, issued.finder.split(".")[0]} & READS_BY_DESIGN.keys():
        return None
    pages = _number(plan, "Shared Hit Blocks") + _number(plan, "Shared Read Blocks")
    held = sum(sizes[table][1] for table in read)
    if pages > max(3 * held, ROWS / 2):
        reason = f"reads {pages:.0f} pages of tables that hold {held}"
        return CostlyRead(issued.finder, reason, issued.sql)
    for table, rows in read.items():
        if rows > sizes[table][0] / 2 and returned < rows / 10:
            reason = f"reads {rows:.0f} rows of {table} to return {returned:.0f}"
            return CostlyRead(issued.finder, reason, issued.sql)
    return None


@dataclass
class VolumeScan:
    """Replays each statement once a run on the volume database, which its first use fills."""

    tables: Mapping[str, Table]
    judged: set[str] = field(default_factory=set)
    #: Each full table's rows and pages; one too small to fill cannot grow, and is not judged.
    sizes: dict[str, tuple[int, int]] = field(default_factory=dict)

    async def fill(self, engine: AsyncEngine) -> None:
        """Fill every table of a freshly migrated database with the generated rows."""
        async with engine.begin() as connection:
            columns = (await connection.execute(text(_COLUMNS))).all()
            await connection.execute(text(_LOOSEN))
            await connection.execute(text("SET LOCAL session_replication_role = replica"))
            parents = {f"{c.table_name}.{c.name}": str(c.parent) for c in columns if c.parent}
            for name, table in self.tables.items():
                own = [c for c in columns if c.table_name == name]
                rows = select(
                    *(literal_column(_value(c, parents)).label(c.name) for c in own)
                ).select_from(func.generate_series(1, ROWS).alias("n"))
                await connection.execute(
                    insert(table).from_select([c.name for c in own], rows).on_conflict_do_nothing()
                )
        async with engine.connect() as connection:
            await connection.execution_options(isolation_level="AUTOCOMMIT")
            await connection.execute(text("VACUUM ANALYZE"))
            sizes = await connection.execute(
                text(
                    "SELECT relname, reltuples::int, relpages FROM pg_class"
                    " WHERE relnamespace = 'public'::regnamespace AND relkind = 'r'"
                )
            )
            self.sizes = {
                str(name): (int(rows), int(pages))
                for name, rows, pages in sizes
                if name in self.tables and rows >= ROWS / 2
            }

    async def costly_reads(
        self, engine: AsyncEngine, statements: Sequence[IssuedStatement]
    ) -> list[CostlyRead]:
        """Replay each statement not yet judged on the full tables, undoing what it writes."""
        fresh = [
            issued
            for issued in statements
            if issued.sql not in self.judged
            and not _PLAIN_INSERT.match(issued.sql)
            and self.sizes.keys() & set(_WORD.findall(issued.sql.lower()))
        ]
        if not fresh:
            return []
        found: list[CostlyRead] = []
        async with engine.connect() as connection:
            transaction = await connection.begin()
            await connection.execute(text("SET LOCAL session_replication_role = replica"))
            for setting, value in PRODUCTION_PLANNER.items():
                await connection.execute(text(f"SET LOCAL {setting} = '{value}'"))
            for issued in fresh:
                if costly := await self._replay(connection, issued):
                    # Left unjudged, so a retry of the test reports it again instead of passing.
                    found.append(costly)
                else:
                    self.judged.add(issued.sql)
            await transaction.rollback()
        return found

    async def _replay(
        self, connection: AsyncConnection, issued: IssuedStatement
    ) -> CostlyRead | None:
        savepoint = await connection.begin_nested()
        try:
            result = await connection.exec_driver_sql(
                f"EXPLAIN (ANALYZE, BUFFERS, TIMING OFF, FORMAT JSON) {issued.sql}",
                issued.parameters,
            )
            document = result.scalar_one()
        except DBAPIError as error:
            if _OTHER_MODEL in str(error):
                # A test's stand-in embedder makes shorter vectors than the ones stored here.
                return None
            raise
        finally:
            await savepoint.rollback()
        [explained] = json.loads(document) if isinstance(document, str) else document
        return judge(issued, explained["Plan"], self.sizes)


VOLUME_SCAN = VolumeScan({table.name: table for table in metadata.sorted_tables})


async def volume_database() -> str:
    """Return this worker's volume database, built once a run."""
    url = worker_database_url("volume")
    if not VOLUME_SCAN.sizes:
        await recreate_migrated_database(url)
        engine = create_test_engine(url)
        await VOLUME_SCAN.fill(engine)
        await engine.dispose()
    return url


class _VolumeLoop:
    """One event loop on a thread of its own, so a run's replays share one warm connection."""

    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        self._engine: AsyncEngine | None = None
        threading.Thread(target=self._loop.run_forever, daemon=True, name="volume-scan").start()

    async def _judge(self, issued: list[IssuedStatement]) -> list[CostlyRead]:
        if self._engine is None:
            self._engine = create_test_engine(await volume_database())
        return await VOLUME_SCAN.costly_reads(self._engine, issued)

    async def costly_reads(self, issued: list[IssuedStatement]) -> list[CostlyRead]:
        return await asyncio.wrap_future(
            asyncio.run_coroutine_threadsafe(self._judge(issued), self._loop)
        )


@functools.cache
def _volume_loop() -> _VolumeLoop:
    return _VolumeLoop()


async def judged_at_volume(issued: list[IssuedStatement]) -> list[CostlyRead]:
    """Return which of a test's statements cost more than they return on the volume database."""
    if os.environ.get("MUTANT_UNDER_TEST"):
        # mutmut forks a warm process for each mutant, and a fork has no volume thread to answer.
        return []
    return await _volume_loop().costly_reads(issued)
