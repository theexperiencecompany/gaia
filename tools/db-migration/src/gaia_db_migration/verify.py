"""Prove the target holds exactly what the source does: mise db:verify.

For every spec, every source document is normalised and parsed again (the transfer's own
path), then read back from the target through the app's own repository and compared in one
canonical form. Any difference fails, reported by collection, id and field path, never by value.
Counts reconcile per spec: read = moved + quarantined + dropped by decision, and each parent
table holds exactly the rows its specs moved; a table that does not names the rows the source no
longer holds; one whose own TTL expiry has passed is expected gone (ttl.py), in every run.
Then every foreign key is checked row by row and no constraint may be left NOT VALID.
A rehearsal, whose source keeps writing, passes the catch-up's read instant (--drift-after): a
difference whose row says it changed after that instant is drift, reported apart, not a failure.
"""

import argparse
import asyncio
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
import json
from pathlib import Path

from pymongo.database import Database
from sqlalchemy import and_, exists, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncConnection

from app.config.settings import settings
from app.db.postgresql import NUL_STAND_IN, Base, get_postgresql_engine, run_with_postgres
from app.db.schema_migrations import not_valid_constraints
from gaia_db_migration import load
from gaia_db_migration.catchup import read_since
from gaia_db_migration.drift import STAMPS, DriftWindow
from gaia_db_migration.fidelity import canonical
from gaia_db_migration.mapping import SPECS
from gaia_db_migration.mapping.integrations import platform_integrations
from gaia_db_migration.mapping.keys import INTEGRATIONS
from gaia_db_migration.normalise import parse_iso
from gaia_db_migration.pipeline import BATCH, Prepared, prepare
from gaia_db_migration.plan import load_order, referenced_keys
from gaia_db_migration.references import KeyIndex
from gaia_db_migration.source import RawDocument, connect_read_only
from gaia_db_migration.spec import (
    CollectionSpec,
    Quarantined,
    Superseded,
    joined_key,
    split_key,
)
from gaia_db_migration.transfer import DEFAULT_REPORT, target_keys
from gaia_db_migration.ttl import NO_EXPIRY, Expiry, expired, ttl_expiry

DEFAULT_VERIFY_REPORT = Path(".agents/db-migration/verify-report.json")
GONE = "in the target, gone from the source"
EXPIRED = "in the target, expired from the source by its TTL"


@dataclass
class SpecResult:
    read: int = 0
    moved: int = 0
    quarantined: int = 0
    dropped: int = 0
    differences: list[str] = field(default_factory=list)
    #: Differences whose source document changed after the catch-up read: live writes, not failures.
    drift: list[str] = field(default_factory=list)
    #: The key each moved document reads back by, to name a table's rows the source lacks.
    keys: set[str] = field(default_factory=set)
    missing: int = 0
    missing_drift: int = 0


@dataclass
class Verdict:
    specs: dict[str, SpecResult] = field(default_factory=dict)
    table_counts: list[str] = field(default_factory=list)
    #: Count and gone-row lines a table owes only to rows written after the catch-up read.
    table_drift: dict[str, list[str]] = field(default_factory=dict)
    #: Rows the source's TTL deleted once their own expiry passed: expected gone, by table.
    expired: dict[str, list[str]] = field(default_factory=dict)
    #: Count lines every row of which is drift or expired.
    explained_counts: list[str] = field(default_factory=list)
    foreign_keys: list[str] = field(default_factory=list)
    not_valid: list[str] = field(default_factory=list)

    @property
    def failures(self) -> list[str]:
        found = [d for result in self.specs.values() for d in result.differences]
        return found + self.table_counts + self.foreign_keys + self.not_valid

    def drift_counts(self) -> dict[str, int]:
        """Count the drift lines by collection or table."""
        counts = Counter({name: len(r.drift) for name, r in self.specs.items() if r.drift})
        counts.update({name: len(lines) for name, lines in self.table_drift.items()})
        return dict(sorted(counts.items()))


@dataclass(frozen=True)
class CountCheck:
    """A table whose row count is not what its specs moved, and the rows that account for it."""

    table: str
    held: int
    moved: int
    missing: int
    missing_drift: int
    strays: int

    @property
    def line(self) -> str:
        return f"{self.table}: holds {self.held} rows, the source moved {self.moved}"

    def explained(self, stray_failures: int) -> bool:
        """Tell whether every row the count is off by is named, and each one is drift or expired."""
        named = self.held == self.moved - self.missing + self.strays
        return named and self.missing == self.missing_drift and stray_failures == 0


def differing_paths(expected: object, actual: object, path: str = "") -> Iterator[str]:
    """Yield the path of every leaf where two canonical values differ."""
    if isinstance(expected, Mapping) and isinstance(actual, Mapping):
        for key in sorted(set(expected) | set(actual), key=str):
            yield from differing_paths(
                expected.get(key), actual.get(key), f"{path}.{key}" if path else str(key)
            )
        return
    if isinstance(expected, list) and isinstance(actual, list) and len(expected) == len(actual):
        for position, (left, right) in enumerate(zip(expected, actual, strict=True)):
            yield from differing_paths(left, right, f"{path}[{position}]")
        return
    if isinstance(expected, str) and "\x00" in expected:
        expected = expected.replace("\x00", NUL_STAND_IN)
    if expected != actual and not _same_instant(expected, actual):
        yield path or "<document>"


def _same_instant(expected: object, actual: object) -> bool:
    """Tell whether two values are one instant, a timestamp and its ISO text (a JSONB value stores text)."""
    pair = (expected, actual)
    stamp = next((value for value in pair if isinstance(value, datetime)), None)
    text_value = next((value for value in pair if isinstance(value, str)), None)
    if stamp is None or text_value is None:
        return False
    try:
        parsed = parse_iso(text_value, "")
    except Quarantined:
        return False
    return parsed is not None and canonical(parsed) == canonical(stamp)


def quarantined_ids(report: Path) -> dict[str, set[str]]:
    """Read which documents the transfer left behind, by spec name."""
    entries = json.loads(report.read_text())["entries"]
    found: dict[str, set[str]] = {}
    for entry in entries:
        found.setdefault(entry["collection"], set()).add(entry["id"])
    return found


async def verify_spec(
    source: Database[RawDocument],
    prepared: Prepared,
    index: KeyIndex,
    left_behind: set[str],
    window: DriftWindow | None = None,
) -> SpecResult:
    """Compare every document of one spec with what the target reads back for it."""
    spec = prepared.spec
    result = SpecResult()
    expected: dict[str, tuple[RawDocument, object]] = {}

    def differs(raw: RawDocument, what: str) -> bool:
        """Record one difference, as drift when the document says it changed after the read."""
        drift = window is not None and window.wrote(raw)
        (result.drift if drift else result.differences).append(f"{spec.name} {raw['_id']}: {what}")
        return drift

    async def compare() -> None:
        found = await spec.read_back(list(expected))
        for key, (raw, wanted) in expected.items():
            if key not in found:
                result.missing += 1
                result.missing_drift += differs(raw, "missing from the target")
                continue
            for path in differing_paths(wanted, canonical(found[key])):
                differs(raw, f"{path} differs")
        expected.clear()

    for raw in prepared.documents(source):
        result.read += 1
        document_id = str(raw["_id"])
        if prepared.deduped(raw):
            result.dropped += 1
            continue
        try:
            key, wanted = spec.expect(prepared.normalise(raw, index, deferred=True))
        except Superseded:
            result.dropped += 1
            continue
        except Quarantined:
            result.quarantined += 1
            if document_id not in left_behind:
                differs(raw, "refused here, moved by the transfer")
            continue
        if document_id in left_behind:
            result.quarantined += 1
            continue
        result.moved += 1
        result.keys.add(key)
        expected[key] = (raw, wanted)
        if len(expected) >= BATCH:
            await compare()
    if expected:
        await compare()
    return result


def stray_lines(
    table: str,
    key_columns: Sequence[str],
    rows: Iterable[Mapping[str, object]],
    window: DriftWindow | None,
    checked_at: datetime,
    expiry: Expiry = NO_EXPIRY,
) -> tuple[list[str], list[str], list[str]]:
    """Sort each target row the source no longer holds into failures, drift and expired.

    Expired: its own TTL expiry is at or before checked_at. Drift: it postdates the read.
    """
    failures: list[str] = []
    drift: list[str] = []
    gone: list[str] = []
    for row in rows:
        key = joined_key([row[column] for column in key_columns])
        if expired(row, expiry, checked_at):
            gone.append(f"{table} {key}: {EXPIRED}")
        elif window is not None and window.wrote(row):
            drift.append(f"{table} {key}: {GONE}")
        else:
            failures.append(f"{table} {key}: {GONE}")
    return failures, drift, gone


async def stray_rows(
    connection: AsyncConnection,
    table: str,
    key_columns: Sequence[str],
    expected: set[str],
    expiry: Expiry = NO_EXPIRY,
) -> list[dict[str, object]]:
    """Return the key and stamps of each row of table whose key no moved document reads back by."""
    target = load.table(table)
    columns = [target.c[c] for c in key_columns]
    held = {joined_key(row) for row in await connection.execute(select(*columns))}
    gone = [split_key(key, len(columns)) for key in sorted(held - expected)]
    named = dict.fromkeys((*STAMPS, *expiry, "id"))
    stamps = [target.c[c] for c in named if c in target.c and c not in key_columns]
    found: list[dict[str, object]] = []
    for start in range(0, len(gone), BATCH):
        batch = gone[start : start + BATCH]
        rows = await connection.execute(
            select(*columns, *stamps).where(tuple_(*columns).in_(batch))
        )
        found += [dict(row) for row in rows.mappings()]
    return found


async def table_counts(
    connection: AsyncConnection,
    specs: Sequence[CollectionSpec],
    verdict: Verdict,
    seeded: Mapping[str, set[str]],
    window: DriftWindow | None = None,
    expiries: Mapping[str, Expiry] | None = None,
) -> None:
    checked_at = datetime.now(UTC)
    """Each spec's parent table holds exactly the rows its specs moved and the transfer seeded, no more."""
    owners: dict[str, list[CollectionSpec]] = {name: [] for name in seeded}
    for spec in specs:
        if spec.row_per_document:
            owners.setdefault(spec.tables[0], []).append(spec)
    for name, owning in sorted(owners.items()):
        results = [verdict.specs[spec.name] for spec in owning]
        held = (
            await connection.execute(select(func.count()).select_from(load.table(name)))
        ).scalar_one()
        check = CountCheck(
            name,
            held=held,
            moved=len(seeded.get(name, ())) + sum(r.moved for r in results),
            missing=sum(r.missing for r in results),
            missing_drift=sum(r.missing_drift for r in results),
            strays=0,
        )
        if held == check.moved:
            continue
        (key_columns,) = {spec.key_columns for spec in owning}
        expected = set(seeded.get(name, ())).union(*(r.keys for r in results))
        expiry = (expiries or {}).get(name, NO_EXPIRY)
        strays = await stray_rows(connection, name, key_columns, expected, expiry)
        failures, drift, gone = stray_lines(name, key_columns, strays, window, checked_at, expiry)
        check = replace(check, strays=len(strays))
        verdict.table_counts += failures
        if gone:
            verdict.expired[name] = gone
        if drift:
            verdict.table_drift[name] = drift
        explained = check.explained(stray_failures=len(failures))
        (verdict.explained_counts if explained else verdict.table_counts).append(check.line)


def source_expiries(
    source: Database[RawDocument], specs: Sequence[CollectionSpec]
) -> dict[str, Expiry]:
    """Read each counted table's source TTL indexes, by table: the TTL monitor deletes through the freeze."""
    return {
        spec.tables[0]: ttl_expiry(source, spec.collection)
        for spec in specs
        if spec.row_per_document
    }


async def foreign_keys(connection: AsyncConnection, verdict: Verdict) -> None:
    """Every foreign key holds for every row, NOT VALID or not."""
    for table in Base.metadata.sorted_tables:
        for key in table.foreign_key_constraints:
            parent = key.referred_table.alias("referred")
            pairs = [(element.parent, parent.c[element.column.name]) for element in key.elements]
            orphans = (
                await connection.execute(
                    select(func.count())
                    .select_from(table)
                    .where(
                        and_(*(child.is_not(None) for child, _ in pairs)),
                        ~exists().where(and_(*(child == referred for child, referred in pairs))),
                    )
                )
            ).scalar_one()
            if orphans:
                verdict.foreign_keys.append(
                    f"{table.name} -> {parent.name}: {orphans} rows name no row"
                )


async def constraints_left_not_valid(connection: AsyncConnection, verdict: Verdict) -> None:
    """Name every constraint still NOT VALID: the transfer validates each one it adds."""
    verdict.not_valid = [
        f"{constraint.table}.{constraint.name}: NOT VALID"
        for constraint in await connection.run_sync(not_valid_constraints)
    ]


async def verify(
    source: Database[RawDocument], transfer_report: Path, window: DriftWindow | None = None
) -> Verdict:
    verdict = Verdict()
    left_behind = quarantined_ids(transfer_report)
    engine = await get_postgresql_engine()
    async with engine.connect() as connection:
        index = await target_keys(connection, referenced_keys(SPECS))
    specs = load_order(SPECS)
    for spec in specs:
        result = await verify_spec(
            source, prepare(spec, source), index, left_behind.get(spec.name, set()), window
        )
        verdict.specs[spec.name] = result
        print(
            f"{spec.name}: {result.read} read, {result.moved} compared, {result.quarantined} "
            f"quarantined, {result.dropped} dropped by decision, "
            f"{len(result.differences)} differences, {len(result.drift)} drift",
            flush=True,
        )
    async with engine.connect() as connection:
        await table_counts(
            connection,
            specs,
            verdict,
            {INTEGRATIONS.table: {integration.id for integration in platform_integrations(source)}},
            window,
            source_expiries(source, specs),
        )
        await foreign_keys(connection, verdict)
        await constraints_left_not_valid(connection, verdict)
    return verdict


def report(verdict: Verdict, window: DriftWindow | None) -> dict[str, object]:
    return {
        "specs": {
            name: {k: v for k, v in result.__dict__.items() if k != "keys"}
            for name, result in verdict.specs.items()
        },
        "table_counts": verdict.table_counts,
        "drift_after": None if window is None else window.after.isoformat(),
        "drift": verdict.drift_counts(),
        "table_drift": verdict.table_drift,
        "expired": {name: len(lines) for name, lines in verdict.expired.items()},
        "expired_rows": verdict.expired,
        "explained_counts": verdict.explained_counts,
        "foreign_keys": verdict.foreign_keys,
        "not_valid": verdict.not_valid,
    }


def main() -> None:
    parser = argparse.ArgumentParser(prog="db-verify", description=__doc__)
    parser.add_argument("--transfer-report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--report", type=Path, default=DEFAULT_VERIFY_REPORT)
    parser.add_argument(
        "--drift-after",
        type=Path,
        help="rehearsal only: the file a catch-up's --record-since wrote. A difference whose row "
        "changed after that instant is drift, not a failure. Never in the cutover: writes are frozen",
    )
    args = parser.parse_args()
    window = None if args.drift_after is None else DriftWindow.since(read_since(args.drift_after))
    print(f"verifying {settings.POSTGRES_URL.rsplit('@', 1)[-1]} against the source", flush=True)
    verdict = asyncio.run(
        run_with_postgres(verify(connect_read_only(), args.transfer_report, window))
    )
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report(verdict, window), indent=2))
    drift = verdict.drift_counts()
    if window is not None:
        listed = ", ".join(f"{name} {count}" for name, count in drift.items()) or "none"
        print(f"drift, written after {window.after.isoformat()}: {sum(drift.values())} ({listed})")
    gone = {name: len(lines) for name, lines in verdict.expired.items()}
    listed = ", ".join(f"{name} {count}" for name, count in gone.items()) or "none"
    print(f"expired by the source's TTL, expected gone: {sum(gone.values())} ({listed})")
    failures = verdict.failures
    for failure in failures[:50]:
        print(f"  {failure}")
    if failures:
        raise SystemExit(f"verify failed: {len(failures)} differences; see {args.report}")
    print("verify passed: zero unexplained differences")
