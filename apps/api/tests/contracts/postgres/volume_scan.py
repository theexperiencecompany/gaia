"""Replay every statement the contract suite sends on tables full of other people's rows.

The rows a test leaves behind are copied thousands of times under new keys, so each copy is a
valid row of someone else's. A statement that then reads most of a table to return almost
nothing, or reads more pages than its tables have, costs more with every user GAIA gains.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
import json
import re
from typing import cast

from sqlalchemy import Row, Table, func, insert, literal_column, select, text, true
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from tests.contracts.postgres.index_plans import IssuedStatement
from tests.contracts.postgres.read_volume import PRODUCTION_PLANNER

COPIES = 1000
#: Rows of one table copied; more only repeats the same shapes.
SEED_ROWS = 2
#: A read that returns this many rows was asked for a page of them, and stops there.
FULL_PAGE = 50
#: Finders, or whole repositories, whose work is to read a whole table, each with who waits for it.
READS_BY_DESIGN: Mapping[str, str] = {
    # Nobody waits: scripts, and jobs that run once a day or less often than they take.
    "AnalyticsGroundTruth": "the reconcile script and the nightly product totals",
    "LLMCallsRepository.before_recorder": "the one-shot cost backfill",
    "LLMCallsRepository.rank_thresholds": "the daily badge ranks, over every user's calls",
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
    "IntegrationsRepository.all_with_tools": "every app's tools, cached for a day",
}
#: Its row is already there when it is replayed, and what it reads is only its own keys.
_PLAIN_INSERT = re.compile(r"\s*INSERT INTO \w+ \([^)]*\) VALUES", re.IGNORECASE)
#: A table a statement reads: what follows FROM and its kin, or qualifies a column.
_TABLE = re.compile(r"\b(?:from|join|update|into)\s+(?:only\s+)?([a-z_]\w*)|\b([a-z_]\w*)\.")

_COLUMNS = r"""
SELECT a.attname AS name, format_type(a.atttypid, NULL) AS type,
       a.attidentity <> '' OR pg_get_serial_sequence(CAST(:table AS text), a.attname) IS NOT NULL
           AS numbered,
       EXISTS (SELECT 1 FROM pg_index i WHERE i.indrelid = a.attrelid AND i.indisunique
               AND a.attnum = ANY(i.indkey)) AS is_unique,
       EXISTS (SELECT 1 FROM pg_constraint c WHERE c.conrelid = a.attrelid AND c.contype = 'f'
               AND a.attnum = ANY(c.conkey)) AS is_reference,
       EXISTS (SELECT 1 FROM pg_constraint c WHERE c.conrelid = a.attrelid AND c.contype = 'c'
               AND c.conkey = ARRAY[a.attnum]
               AND pg_get_constraintdef(c.oid) ~ '(ANY \(|= '')') AS is_closed_set
FROM pg_attribute a
WHERE a.attrelid = CAST(:table AS regclass) AND a.attnum > 0 AND NOT a.attisdropped
  AND a.attgenerated = ''
"""
#: A unique key Postgres computes from other columns: copies of those would collide on it.
_COMPUTED_UNIQUE_INDEXES = """
SELECT i.indexrelid::regclass::text, pg_get_indexdef(i.indexrelid) FROM pg_index i
WHERE i.indrelid = CAST(:table AS regclass) AND i.indisunique
  AND (i.indexprs IS NOT NULL OR EXISTS (
      SELECT 1 FROM pg_attribute a
      WHERE a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey) AND a.attgenerated <> ''))
"""


@dataclass(frozen=True)
class CostlyRead:
    """A statement whose cost follows the size of the tables, not what it was asked for."""

    finder: str
    reason: str
    sql: str

    def __str__(self) -> str:
        return f"{self.finder}: {self.reason}\n    {' '.join(self.sql.split())[:400]}"


def _copied(name: str, kind: str, *, is_key: bool) -> str:
    """Return the SQL value of a column in copy n: a key becomes one no other row has."""
    column = f's."{name}"'
    if not is_key:
        return column
    hashed = f"md5({column}::text || n)"
    number = f"({COPIES} * 1000 + n)"
    match kind:
        case "text" | "character varying":
            # An ObjectId-format id or a digest stays one; a uuid stays one; a word gets a suffix.
            return (
                f"CASE WHEN {column} ~ '[0-9a-f]{{24}}$' THEN left({column}, -24) || left({hashed}, 24)"
                f" WHEN {column} ~ '^[0-9a-f-]{{36}}$' THEN {hashed}::uuid::text"
                f" ELSE {column} || '-' || n END"
            )
        case "uuid":
            return f"{hashed}::uuid"
        case "date":
            return f"{column} + ({SEED_ROWS} * {COPIES} + n)::int"
        case "timestamp with time zone":
            return f"{column} + n * interval '1 microsecond'"
        case "text[]":
            suffixed = f"replace(array_to_string({column}, ','), ',', '-' || n || ',') || '-' || n"
            return (
                f"CASE WHEN cardinality({column}) = 0 THEN {column}"
                f" ELSE string_to_array({suffixed}, ',') END"
            )
        case "bigint":
            return number
        case _:
            return column


def _names_someone(column: Row[tuple[object, ...]]) -> bool:
    """Whether a column says which row or whose it is, rather than what state it is in."""
    return bool(
        column.is_unique or column.is_reference or str(column.name).endswith(("_id", "_ids"))
    )


async def _fill(connection: AsyncConnection, table: Table) -> int:
    """Copy the table's rows COPIES times; return how many rows it then holds."""
    columns = (await connection.execute(text(_COLUMNS), {"table": table.name})).all()
    keys = [c for c in columns if c.is_unique]
    if keys and all(c.is_closed_set for c in keys):
        # One row per member of a fixed set: it cannot grow.
        return 0
    computed = await connection.execute(text(_COMPUTED_UNIQUE_INDEXES), {"table": table.name})
    for name, definition in computed.all():
        # The index still serves its lookups; only its uniqueness goes.
        await connection.execute(text(f"DROP INDEX {name}"))
        await connection.execute(text(definition.replace("UNIQUE INDEX", "INDEX", 1)))
    copied = [c for c in columns if not c.numbered]
    # A row's copies are numbered past every other row's, so no two share a key.
    seeds = (
        select(literal_column("*"), func.row_number().over().label("seed"))
        .select_from(table)
        .limit(SEED_ROWS)
        .subquery("s")
    )
    number = (
        func.generate_series(
            literal_column("s.seed") * COPIES, (literal_column("s.seed") + 1) * COPIES - 1
        )
        .table_valued("n", name="g")
        .render_derived()
    )
    values = [
        literal_column(
            _copied(c.name, c.type, is_key=_names_someone(c) and not c.is_closed_set)
        ).label(c.name)
        for c in copied
    ]
    rows = select(*values).select_from(seeds.join(number.lateral(), true()))
    await connection.execute(insert(table).from_select([c.name for c in copied], rows))
    await connection.execute(text(f"ANALYZE {table.name}"))
    return int(await connection.scalar(select(func.count()).select_from(table)) or 0)


def _nodes(plan: Mapping[str, object]) -> Iterator[Mapping[str, object]]:
    yield plan
    for child in cast("list[Mapping[str, object]]", plan.get("Plans", [])):
        yield from _nodes(child)


def _number(node: Mapping[str, object], key: str) -> float:
    return float(cast("float", node.get(key, 0)))


def judge(
    issued: IssuedStatement, plan: Mapping[str, object], sizes: Mapping[str, tuple[int, int]]
) -> CostlyRead | None:
    """Return what makes the replayed plan costly, given each filled table's (rows, pages)."""
    returned = _number(plan, "Actual Rows")
    if plan.get("Node Type") == "ModifyTable":
        returned = max((_number(n, "Actual Rows") for n in _nodes(plan)), default=0)
    read: dict[str, float] = {}
    for node in _nodes(plan):
        table = str(node.get("Relation Name"))
        if table in sizes and "Scan" in str(node.get("Node Type")):
            rows = _number(node, "Actual Rows") + _number(node, "Rows Removed by Filter")
            read[table] = read.get(table, 0) + rows * _number(node, "Actual Loops")
    if returned >= FULL_PAGE:
        return None
    pages = _number(plan, "Shared Hit Blocks") + _number(plan, "Shared Read Blocks")
    held = sum(sizes[table][1] for table in read)
    if pages > max(3 * held, COPIES / 2) and returned < sum(read.values()) / 10:
        return CostlyRead(
            issued.finder, f"reads {pages:.0f} pages of tables that hold {held}", issued.sql
        )
    for table, rows in read.items():
        if rows > sizes[table][0] / 2 and returned < rows / 10:
            return CostlyRead(
                issued.finder,
                f"reads {rows:.0f} rows of {table} to return {returned:.0f}",
                issued.sql,
            )
    return None


async def _replay(
    connection: AsyncConnection, issued: IssuedStatement, sizes: Mapping[str, tuple[int, int]]
) -> CostlyRead | None:
    """Run the statement on the filled tables, undo it, and judge what it read."""
    savepoint = await connection.begin_nested()
    try:
        result = await connection.exec_driver_sql(
            f"EXPLAIN (ANALYZE, BUFFERS, TIMING OFF, FORMAT JSON) {issued.sql}", issued.parameters
        )
        document = result.scalar_one()
    except IntegrityError:
        # The row it inserts is the one its own test already stored.
        if issued.sql.lstrip().upper().startswith("INSERT"):
            return None
        raise
    finally:
        await savepoint.rollback()
    if {issued.finder, issued.finder.split(".")[0]} & READS_BY_DESIGN.keys():
        return None
    [explained] = json.loads(document) if isinstance(document, str) else document
    return judge(issued, explained["Plan"], sizes)


@dataclass
class VolumeScan:
    """Replays each statement once a run, in the first test whose rows can fill its tables."""

    tables: Mapping[str, Table]
    judged: set[str] = field(default_factory=set)

    def _tables_of(self, sql: str) -> set[str]:
        return self.tables.keys() & {
            name for pair in _TABLE.findall(sql.lower()) for name in pair if name
        }

    async def _stocked(self, connection: AsyncConnection, names: set[str]) -> set[str]:
        """Return which of the tables hold a row to copy."""
        ordered = sorted(names)
        held = await connection.execute(
            select(*(select(self.tables[name]).exists().label(name) for name in ordered))
        )
        return {name for name, has_rows in zip(ordered, held.one(), strict=True) if has_rows}

    async def costly_reads(
        self, engine: AsyncEngine, statements: Sequence[IssuedStatement]
    ) -> list[CostlyRead]:
        """Fill the tables the not yet judged statements name, replay each one, and undo it all."""
        fresh = [
            (issued, named)
            for issued in statements
            if issued.sql not in self.judged
            and not _PLAIN_INSERT.match(issued.sql)
            and (named := self._tables_of(issued.sql))
        ]
        if not fresh:
            return []
        found: list[CostlyRead] = []
        async with engine.connect() as connection:
            transaction = await connection.begin()
            stocked = await self._stocked(connection, set().union(*(named for _, named in fresh)))
            # Filling is the expensive part, so only for a statement every table of which has a row.
            fresh = [(issued, named) for issued, named in fresh if named <= stocked]
            # The copies skip foreign keys and triggers: a copy's parent may not be among them.
            await connection.execute(text("SET LOCAL session_replication_role = replica"))
            for setting, value in PRODUCTION_PLANNER.items():
                await connection.execute(text(f"SET LOCAL {setting} = '{value}'"))
            sizes: dict[str, tuple[int, int]] = {}
            for table in sorted(set().union(*(named for _, named in fresh))):
                if rows := await _fill(connection, self.tables[table]):
                    pages = await connection.scalar(
                        text(f"SELECT pg_relation_size('{table}') / 8192")
                    )
                    sizes[table] = (rows, int(pages or 0))
            for issued, _ in fresh:
                costly = await _replay(connection, issued, sizes)
                if costly:
                    # Left unjudged, so a retry of the test reports it again instead of passing.
                    found.append(costly)
                else:
                    self.judged.add(issued.sql)
            await transaction.rollback()
        return found
