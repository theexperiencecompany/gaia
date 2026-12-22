"""Copy the source Mongo into a target Postgres at the Alembic head: mise db:transfer.

Each document is normalised by the named functions its collection lists, its references are
resolved against the rows already loaded, and it is parsed through its model with nothing lost
or changed (fidelity.py). Its rows come from the app's own repository mapping. Collections load
in reference order with COPY, one transaction per collection. Documents that cannot move go to
quarantine, and the run fails unless the accept file lists every one. Then the deferred
references are linked, the NOT VALID foreign keys validated and sequences reset. Re-running
clears the transferred tables and loads them again. A catch-up (--since, after a pre-copy run
with --record-since) upserts instead the tables the big collections name, and moves only the big
collections' documents written since (catchup.py).
"""

import argparse
import asyncio
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
import json
from pathlib import Path
import time

from alembic.script import ScriptDirectory
from asyncpg.exceptions import IntegrityConstraintViolationError
from pymongo.database import Database
from sqlalchemy import Text, any_, bindparam, delete, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from sqlalchemy.sql.elements import Null

from app.config.settings import settings
from app.db.postgresql import create_postgres_engine
from app.db.repositories.integrations import platform_upsert
from app.db.schema_migrations import alembic_config, validate_constraints
from app.db.tables.productivity import TodoWatchRepeatClaimRow
from app.db.tables.vectors import CanvasEmbedding, DocumentEmbedding, TodoEmbedding
from gaia_db_migration import load
from gaia_db_migration.catchup import (
    ROW_KEY_SOURCE,
    Delta,
    changed_since,
    read_since,
    source_instant,
    with_replayed_runs,
    write_since,
)
from gaia_db_migration.mapping import SPECS
from gaia_db_migration.mapping.integrations import platform_integrations
from gaia_db_migration.mapping.keys import INTEGRATIONS
from gaia_db_migration.pipeline import Prepared, prepare
from gaia_db_migration.plan import check_decided, load_order, referenced_keys, writers_of
from gaia_db_migration.quarantine import Quarantine, read_accepted, write_accept_draft
from gaia_db_migration.references import KeyIndex, get_path, set_path
from gaia_db_migration.source import RawDocument, connect_read_only
from gaia_db_migration.spec import (
    CollectionSpec,
    KeySet,
    OnMissing,
    Quarantined,
    Row,
    Superseded,
    TableRows,
)

FLUSH_ROWS = 2000
DEFAULT_REPORT = Path(".agents/db-migration/transfer-report.json")


class QuarantineNotAcceptedError(RuntimeError):
    """Documents were left behind that the accept file does not list."""


@dataclass
class TableTiming:
    rows: int = 0
    seconds: float = 0.0


@dataclass
class SpecCounts:
    source: int = 0
    moved: int = 0
    quarantined: int = 0
    #: Quarantined documents whose move itself failed: no row names them, so settling drops any old one.
    rowless: int = 0
    deduped: int = 0
    superseded: int = 0
    #: Batches the database refused whole, so each of their documents went in on its own.
    retried_batches: int = 0
    seconds: float = 0.0


#: Tables no collection fills, cleared with the rows the transfer replaces: the vectors, rebuilt by
#: the vector catch-up, and the watches' repeat holds, dropped by decision (todo_watch_holds_dropped).
DERIVED_TABLES = (
    TodoEmbedding.__tablename__,
    CanvasEmbedding.__tablename__,
    DocumentEmbedding.__tablename__,
    TodoWatchRepeatClaimRow.__tablename__,
)


@dataclass
class Run:
    """What one run learned: keys loaded, documents left behind, links owed, and timings."""

    index: KeyIndex = field(default_factory=KeyIndex)
    quarantine: Quarantine = field(default_factory=Quarantine)
    wanted: set[KeySet] = field(default_factory=set)
    #: Tables upserted rather than truncated, and what their collection does with the rows its source
    #: lacks: one an unowned table references (users), and in a catch-up each incremental table.
    upserted: dict[str, load.Absent] = field(default_factory=dict)
    #: Row keys the run wrote from outside the source (the platform integrations), by table.
    seeded: dict[str, set[str]] = field(default_factory=dict)
    #: (table, column, target) -> row key -> referenced key, for the deferred references.
    links: dict[tuple[str, str, KeySet], dict[str, str]] = field(
        default_factory=lambda: defaultdict(dict)
    )
    counts: dict[str, SpecCounts] = field(default_factory=lambda: defaultdict(SpecCounts))
    changed: Counter[str] = field(default_factory=Counter)
    #: "table.column" -> rows of an older table deleted or cleared for naming a parent not moved.
    settled: dict[str, int] = field(default_factory=dict)
    timings: dict[str, TableTiming] = field(default_factory=lambda: defaultdict(TableTiming))
    seconds: float = 0.0


def alembic_head() -> str:
    head = ScriptDirectory.from_config(alembic_config()).get_current_head()
    if head is None:
        raise RuntimeError("the app ships no Alembic revision")
    return head


async def target_keys(connection: AsyncConnection, keysets: set[KeySet]) -> KeyIndex:
    """Read the keys the target holds for keysets."""
    index = KeyIndex()
    for keyset in keysets:
        columns = [load.table(keyset.table).c[c] for c in keyset.columns]
        rows = await connection.execute(select(*columns))
        index.add(keyset, (tuple(str(value) for value in row) for row in rows))
    return index


#: A deferred reference held back from a moved row: (table, column, target), the row's key, the value.
Link = tuple[tuple[str, str, KeySet], str, str]


def _parent_key(spec: CollectionSpec, rows: TableRows) -> str:
    """Return the key of the parent row a document moved into, as the table holds it."""
    table = spec.tables[0]
    (row,) = rows[table]
    return str(row[load.row_key(load.table(table)).name])


def _hold_back_deferred(spec: CollectionSpec, rows: TableRows) -> list[Link]:
    """Null each deferred column in a document's moved rows; return what the link pass sets back."""
    held: list[Link] = []
    for reference in spec.references:
        if reference.deferred is None:
            continue
        table = reference.deferred_table or spec.tables[0]
        key = load.row_key(load.table(table)).name
        for row in rows.get(table, []):
            value = row.get(reference.deferred)
            if value is None or isinstance(value, Null):
                continue
            row[reference.deferred] = None
            held.append(((table, reference.deferred, reference.target), str(row[key]), str(value)))
    return held


def _self_references(spec: CollectionSpec) -> list[tuple[str, str, OnMissing]]:
    return [
        (reference.paths[0], reference.target.table, reference.on_missing)
        for reference in spec.references
        if reference.target.table in spec.tables and reference.deferred is None
    ]


def refusal_reason(refused: IntegrityConstraintViolationError) -> str:
    """Name the constraint a refused document broke, or the column when it has no name (NOT NULL)."""
    named = refused.as_dict()
    column = f"{named.get('table_name')}.{named.get('column_name')}"
    where = named.get("constraint_name") or column
    return f"refused by the database: {type(refused).__name__} {where}"


async def move_collection(
    connection: AsyncConnection, source: Database[RawDocument], prepared: Prepared, run: Run
) -> None:
    """Load one spec's documents in batches; then, for an upserted table, settle the rows it lacks."""
    spec = prepared.spec
    counts = run.counts[spec.name]
    within = _self_references(spec)
    absent = run.upserted.get(spec.tables[0])
    #: Row keys of the documents the source holds, moved or quarantined; not those dropped by decision.
    present: set[str] = set()
    held: list[tuple[RawDocument, dict[str, list[Row]]]] = []
    for raw in prepared.documents(source):
        counts.source += 1
        if prepared.deduped(raw):
            counts.deduped += 1
            continue
        try:
            document = prepared.normalise(raw, run.index, deferred=False)
            moved = spec.move(document)
        except Superseded:
            counts.superseded += 1
            continue
        except Quarantined as refused:
            run.quarantine.add(spec.name, str(raw["_id"]), refused.reason)
            counts.quarantined += 1
            counts.rowless += 1
            continue
        # A document quarantined from here on has rows, so its key is known and its old row stays.
        if absent is not None:
            present.add(_parent_key(spec, moved.rows))
        problems = [
            problem
            for table, rows in moved.rows.items()
            for row in rows
            for problem in load.row_problems(table, row)
        ]
        if problems:
            run.quarantine.add(spec.name, str(raw["_id"]), "; ".join(problems))
            counts.quarantined += 1
            continue
        held.append((document, moved.rows))
        if not within and len(held) >= FLUSH_ROWS:
            await _flush(connection, spec, held, run)
            held = []
    for kept in _resolve_within(spec, held, within, run) if within else [held]:
        await _flush(connection, spec, kept, run)
    if absent is not None:
        await load.settle_absent(
            connection, spec.tables[0], present, absent, run.seeded.get(spec.tables[0], ())
        )


def _resolve_within(
    spec: CollectionSpec,
    held: list[tuple[RawDocument, dict[str, list[Row]]]],
    within: list[tuple[str, str, OnMissing]],
    run: Run,
) -> Iterator[list[tuple[RawDocument, dict[str, list[Row]]]]]:
    """Drop or null references between documents of one collection that did not both move, to a fixpoint."""
    alive = {str(document["_id"]): (document, rows) for document, rows in held}
    changed = True
    while changed:
        changed = False
        for document_id, (document, rows) in list(alive.items()):
            for path, target, on_missing in within:
                value = get_path(document, path)
                if value is None:
                    continue
                if on_missing is OnMissing.PRUNE:
                    if not isinstance(value, list):
                        raise TypeError(
                            f"{path} must hold a list of ids to prune, not {type(value).__name__}"
                        )
                    kept = [item for item in value if str(item) in alive]
                    if len(kept) != len(value):
                        run.index.resolved[f"prune {path} -> {target}"] += len(value) - len(kept)
                        set_path(document, path, kept)
                        rows = spec.move(document).rows
                        alive[document_id] = (document, rows)
                    continue
                if str(value) in alive:
                    continue
                if on_missing is OnMissing.DROP:
                    run.quarantine.add(
                        spec.name, document_id, f"orphan: {path} names a {target} that did not move"
                    )
                    run.counts[spec.name].quarantined += 1
                    del alive[document_id]
                    changed = True
                    break
                run.index.resolved[f"null {path} -> {target}"] += 1
                set_path(document, path, None)
                rows[spec.tables[0]][0][path] = None
    yield list(alive.values())


async def _flush(
    connection: AsyncConnection,
    spec: CollectionSpec,
    held: list[tuple[RawDocument, dict[str, list[Row]]]],
    run: Run,
) -> None:
    """COPY held documents' rows; a constraint a document breaks quarantines that document alone.

    The batch goes in at once, parent table first and one COPY per table, so references between
    its documents resolve. When the database refuses it, each document is retried on its own,
    and the ones it still refuses are quarantined under the constraint they broke. Deferred
    references load null and are linked only for the documents that went in.
    """
    deferred = {id(document): _hold_back_deferred(spec, rows) for document, rows in held}
    try:
        async with connection.begin_nested():
            loaded = await _copy_rows(connection, spec, held, run)
    except IntegrityConstraintViolationError:
        run.counts[spec.name].retried_batches += 1
        loaded = []
        for document, rows in held:
            try:
                async with connection.begin_nested():
                    loaded += await _copy_rows(connection, spec, [(document, rows)], run)
            except IntegrityConstraintViolationError as refused:
                run.quarantine.add(spec.name, str(document["_id"]), refusal_reason(refused))
                run.counts[spec.name].quarantined += 1
    went_in = {id(document) for document, _, _ in loaded}
    run.counts[spec.name].moved += len(went_in)
    for document_id in went_in:
        for link, row_key, value in deferred[document_id]:
            run.links[link][row_key] = value
    for _, table, table_rows in loaded:
        run.timings[table].rows += len(table_rows)
        for keyset in run.wanted:
            if keyset.table == table:
                run.index.add(
                    keyset, (tuple(str(row[c]) for c in keyset.columns) for row in table_rows)
                )


async def _copy_rows(
    connection: AsyncConnection,
    spec: CollectionSpec,
    held: list[tuple[RawDocument, dict[str, list[Row]]]],
    run: Run,
) -> list[tuple[RawDocument, str, list[Row]]]:
    """COPY the rows of held, table by table; return what went in, for the caller to record."""
    loaded: list[tuple[RawDocument, str, list[Row]]] = []
    for table in spec.tables:
        rows = [row for _, by_table in held for row in by_table.get(table, [])]
        if not rows:
            continue
        started = time.perf_counter()
        if table in run.upserted:
            await load.upsert(connection, table, rows)
        else:
            await load.copy(connection, table, rows)
        run.timings[table].seconds += time.perf_counter() - started
        loaded += [(document, table, by_table.get(table, [])) for document, by_table in held]
    return loaded


async def link_deferred(connection: AsyncConnection, run: Run) -> None:
    """Set each deferred reference whose target loaded; the rest stay null, counted."""
    for (table, column, target), by_key in run.links.items():
        live = {key: value for key, value in by_key.items() if run.index.holds(target, (value,))}
        run.index.resolved[f"null {table}.{column} -> {target.table}"] += len(by_key) - len(live)
        await load.link(connection, table, column, live)


async def seed_platform_integrations(
    engine: AsyncEngine, source: Database[RawDocument], run: Run
) -> None:
    """Register every platform integration id before anything that names one loads."""
    seeded = platform_integrations(source)
    async with engine.begin() as connection, load.row_triggers_off(connection):
        await connection.execute(platform_upsert(seeded))
    run.index.add(INTEGRATIONS, ((integration.id,) for integration in seeded))
    run.seeded[INTEGRATIONS.table] = {integration.id for integration in seeded}
    print(f"integrations.platform: {len(seeded)} registered", flush=True)


async def forget_gone(
    connection: AsyncConnection, source: Database[RawDocument], spec: CollectionSpec
) -> int:
    """Delete the rows of an incremental spec whose documents the source no longer holds."""
    target = load.table(spec.tables[0])
    key = load.row_key(target)
    field_name = ROW_KEY_SOURCE[spec.collection]
    held = {str(value) for value in await connection.scalars(select(key))}
    present = {
        str(document[field_name])
        for document in source[spec.collection].find(dict(spec.selects), {field_name: 1})
    }
    gone = sorted(held - present)
    if gone:
        async with load.row_triggers_off(connection):
            await connection.execute(
                delete(target).where(key == any_(bindparam("gone", gone, type_=ARRAY(Text))))
            )
    return len(gone)


def still_left_behind(
    earlier: Quarantine, incremental: list[CollectionSpec], delta: Delta
) -> Quarantine:
    """Keep the earlier run's entries a catch-up does not move again: unchanged incremental documents."""
    kept = {spec.name: {str(i) for i in delta.changed[spec.name]} for spec in incremental}
    return Quarantine(
        [e for e in earlier.entries if e.collection in kept and e.id not in kept[e.collection]]
    )


async def transfer(
    source: Database[RawDocument],
    engine: AsyncEngine,
    accepted: dict[str, set[str]],
    report: Path,
    draft_accept: Path | None = None,
    delta: Delta | None = None,
) -> Run:
    """Copy the source, or with a delta, catch a pre-copied target up to it."""
    check_decided(source.list_collection_names(), SPECS)
    incremental = [spec for spec in SPECS if delta is not None and spec.name in delta.changed]
    replaced = [spec for spec in SPECS if spec not in incremental]
    writers = writers_of(SPECS)
    owned = writers if delta is None else writers_of(replaced)
    cleared = sorted({table for spec in replaced for table in spec.tables})
    run = Run(wanted=referenced_keys(SPECS))
    if delta is not None:
        run.quarantine = still_left_behind(Quarantine.read(report), incremental, delta)
    started = time.perf_counter()
    async with engine.begin() as connection:
        await load.require_head(connection, alembic_head())
        kept = await load.kept_in_target(connection, owned, DERIVED_TABLES)
        unsettled = kept & {table for spec in SPECS for table in spec.tables[1:]}
        if unsettled:
            raise RuntimeError(
                f"kept tables {sorted(unsettled)} are child tables, whose absent rows no collection settles"
            )
        absent = load.Absent.REFUSE if delta is None else load.Absent.DELETE
        run.upserted = dict.fromkeys(kept, absent)
        for spec in incremental:
            run.upserted[spec.tables[0]] = load.Absent.KEEP
            gone = await forget_gone(connection, source, spec)
            print(f"{spec.name}: {gone} rows of deleted documents removed", flush=True)
        await load.truncate(
            connection, [*DERIVED_TABLES, *(t for t in cleared if t not in run.upserted)]
        )
        run.index = await target_keys(connection, {k for k in run.wanted if k.table not in cleared})
    for keyset in run.wanted:
        if keyset.table in cleared:
            run.index.add(keyset, ())
    if INTEGRATIONS.table in cleared:
        await seed_platform_integrations(engine, source, run)
    for spec in load_order(SPECS):
        spec_started = time.perf_counter()
        prepared = prepare(
            spec,
            source,
            delta.changed[spec.name] if delta is not None and spec in incremental else None,
        )
        async with engine.begin() as connection:
            await move_collection(connection, source, prepared, run)
        run.changed.update(prepared.changed)
        counts = run.counts[spec.name]
        counts.seconds = time.perf_counter() - spec_started
        print(
            f"{spec.name}: {counts.source} read, {counts.moved} moved, "
            f"{counts.quarantined} quarantined ({counts.rowless} before any row), "
            f"{counts.deduped + counts.superseded} dropped by decision, "
            f"{counts.retried_batches} batches retried one by one, "
            f"{sum(run.timings[t].seconds for t in spec.tables):.1f}s writing of {counts.seconds:.1f}s",
            flush=True,
        )
    async with engine.begin() as connection:
        await link_deferred(connection, run)
    run.quarantine.write(report)
    if draft_accept is not None:
        write_accept_draft(run.quarantine, draft_accept)
    unaccepted = run.quarantine.unaccepted(accepted)
    if unaccepted:
        raise QuarantineNotAcceptedError(
            f"{len(unaccepted)} quarantined documents are not in the accept file; see {report}"
        )
    async with engine.begin() as connection:
        run.settled = await load.settle(connection, load.predating_keys(owned, DERIVED_TABLES))
        await connection.run_sync(validate_constraints)
        await load.reset_sequences(connection, list(writers))
    run.seconds = time.perf_counter() - started
    return run


def summary(run: Run) -> dict[str, object]:
    return {
        "seconds": round(run.seconds, 1),
        "collections": {name: c.__dict__ for name, c in sorted(run.counts.items())},
        "tables": {name: t.__dict__ for name, t in sorted(run.timings.items())},
        "references_resolved": dict(sorted(run.index.resolved.items())),
        "normalisers_changed": dict(sorted(run.changed.items())),
        "predating_rows_settled": dict(sorted(run.settled.items())),
    }


def main() -> None:
    parser = argparse.ArgumentParser(prog="db-transfer", description=__doc__)
    parser.add_argument(
        "--target-url",
        default=settings.POSTGRES_URL,
        help="the Postgres database to load (default: the app's POSTGRES_URL)",
    )
    parser.add_argument("--accept", type=Path, help="YAML of quarantined ids the founder accepted")
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument(
        "--draft-accept",
        type=Path,
        help="also write every quarantined id as an accept file to review",
    )
    parser.add_argument(
        "--record-since",
        type=Path,
        help="record the source's instant here before reading: a pre-copy's, for a later --since, "
        "or a rehearsal catch-up's, for db-verify --drift-after",
    )
    parser.add_argument(
        "--since",
        type=Path,
        help="a catch-up of a pre-copied target: the file its --record-since wrote",
    )
    args = parser.parse_args()
    if not args.target_url:
        parser.error("no target: pass --target-url or set POSTGRES_URL")
    if args.since and args.since == args.record_since:
        parser.error("--record-since would overwrite the pre-copy's instant --since reads")
    source = connect_read_only()
    engine = create_postgres_engine(args.target_url)
    delta: Delta | None = None
    precopied = read_since(args.since) if args.since else None
    if args.record_since:
        write_since(args.record_since, source_instant(source))
    if precopied is not None:
        delta = with_replayed_runs(source, changed_since(source, precopied))
        print(
            "changed since the pre-copy: "
            + ", ".join(f"{name} {len(ids)}" for name, ids in delta.changed.items()),
            flush=True,
        )

    async def run() -> Run:
        try:
            return await transfer(
                source,
                engine,
                read_accepted(args.accept),
                args.report,
                args.draft_accept,
                delta,
            )
        finally:
            await engine.dispose()

    finished = asyncio.run(run())
    result = summary(finished)
    args.report.with_suffix(".summary.json").write_text(json.dumps(result, indent=2, default=str))
    for table, timing in sorted(finished.timings.items()):
        print(f"  {table}: {timing.rows} rows, COPY {timing.seconds:.1f}s")
    for name, count in sorted(finished.index.resolved.items()):
        print(f"  {name}: {count}")
    print(f"total {finished.seconds:.1f}s")
