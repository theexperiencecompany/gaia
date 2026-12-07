"""Write every Postgres row changed since cutover back into Mongo, in the old shape: mise db:export-back.

The rollback path for the four weeks Mongo stays: a document whose row, or any of its child
rows, changed after --since is rebuilt through the app's repository and replaced in Mongo; a
document whose row was deleted (row_tombstones) is deleted. Mongo then holds what Postgres
does, so the previous image can run on it. Nothing is written to Postgres.
"""

import argparse
import asyncio
from collections import Counter
from datetime import datetime
from pathlib import Path

from pymongo import ASCENDING, DeleteOne, MongoClient, ReplaceOne
from pymongo.collection import Collection
from pymongo.database import Database
from sqlalchemy import Table, select, tuple_
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.sql import Executable

from app.db.postgresql import get_postgresql_engine, run_with_postgres
from app.db.repositories.integrations import integration_repository
from app.db.tables.rollback_log import RowTombstoneRow
from gaia_db_migration import load
from gaia_db_migration.build import mongo_id, plain
from gaia_db_migration.load import DocumentKey, document_key
from gaia_db_migration.mapping import SPECS
from gaia_db_migration.mapping.integrations import STUB
from gaia_db_migration.normalise import parse_iso
from gaia_db_migration.source import RawDocument
from gaia_db_migration.spec import CollectionSpec

TOMBSTONES = RowTombstoneRow.__table__
ID = "id"
OWNER = "user_id"
INTEGRATION_TOOLS = "integration_tools"
#: Parents export-back leaves alone: integration_tools goes back as the stubs stub_changes writes,
#: and deploy_steps records releases of the Postgres build, which the previous build never ran.
NOT_EXPORTED = frozenset({INTEGRATION_TOOLS, "deploy_steps"})
BATCH = 1000


class UnexportableSpecError(RuntimeError):
    """A spec that moves documents has no way back to Mongo."""


def exporters() -> dict[str, CollectionSpec]:
    """Return the spec that owns each parent table: the one named for its own collection."""
    owners: dict[str, CollectionSpec] = {}
    for spec in SPECS:
        if spec.label or spec.tables[0] in NOT_EXPORTED:
            continue
        if spec.export is None:
            raise UnexportableSpecError(f"{spec.name} cannot be exported back")
        owners[spec.tables[0]] = spec
    return owners


def _direct_key(child: Table, parent: Table) -> tuple[str, str] | None:
    """Return the child column naming its parent, and the parent column it names; the owner is not it."""
    for key in child.foreign_key_constraints:
        if key.referred_table is not parent:
            continue
        named = [element for element in key.elements if element.column.name != OWNER]
        if len(named) == 1:
            return named[0].parent.name, named[0].column.name
    return None


def document_filter(parent: Table, key: DocumentKey) -> dict[str, object]:
    """Return the Mongo filter matching the document a parent row's key names."""
    columns = document_key(parent)
    if columns == (ID,):
        return {"_id": mongo_id(key[0])}
    return dict(zip(columns, key, strict=True))


def ensure_lookup_index(collection: Collection[RawDocument], parent: Table) -> None:
    """Index the fields document_filter matches on, unless an index with that key already exists.

    Without it every upsert scans the collection, so a window of n rows costs n squared reads.
    """
    columns = document_key(parent)
    if columns == (ID,):
        return
    key = [(column, ASCENDING) for column in columns]
    if all(index["key"] != key for index in collection.index_information().values()):
        collection.create_index(key)


def _child_link(child: Table, parent: Table) -> tuple[str, str]:
    """Return (child column, parent column) the child's rows name their parent document by.

    The key may go through another child whose key column is itself the key to the parent
    (user_onboarding_steps -> user_onboarding -> users). integration_tools has no key
    (platform integrations have no row); its integration_id is the parent's same-named column.
    """
    direct = _direct_key(child, parent)
    if direct is not None:
        return direct
    for key in child.foreign_key_constraints:
        if len(key.elements) != 1 or key.referred_table is child:
            continue
        (element,) = key.elements
        through = _direct_key(key.referred_table, parent)
        if through is not None and through[0] == element.column.name:
            return element.parent.name, through[1]
    shared = [c.name for c in child.primary_key.columns if c.name in parent.c]
    if len(shared) != 1:
        raise ValueError(f"{child.name} has no key to {parent.name}")
    return shared[0], shared[0]


async def _scalars(connection: AsyncConnection, statement: Executable) -> set[str]:
    return {str(value) for value in (await connection.execute(statement)).scalars()}


async def _keys(connection: AsyncConnection, statement: Executable) -> set[DocumentKey]:
    return {tuple(str(value) for value in row) for row in await connection.execute(statement)}


async def changed_and_deleted(
    connection: AsyncConnection, spec: CollectionSpec, since: datetime
) -> tuple[set[DocumentKey], set[DocumentKey]]:
    """Return the keys of the parent rows to re-export and of the documents to delete."""
    parent = load.table(spec.tables[0])
    columns = [parent.c[name] for name in document_key(parent)]
    changed = await _keys(connection, select(*columns).where(parent.c.updated_at > since))
    for child_name in spec.tables[1:]:
        child = load.table(child_name)
        child_column, parent_column = _child_link(child, parent)
        touched = select(child.c[child_column]).where(child.c.updated_at > since)
        gone = select(TOMBSTONES.c.id).where(
            TOMBSTONES.c.table_name == child_name, TOMBSTONES.c.deleted_at > since
        )
        changed |= await _keys(
            connection,
            select(*columns).where(parent.c[parent_column].in_(touched.union(gone))),
        )
    # A key that includes the owner reads it off the tombstone beside the deleted row's own key.
    recorded = (TOMBSTONES.c.user_id, TOMBSTONES.c.id) if len(columns) == 2 else (TOMBSTONES.c.id,)
    deleted = await _keys(
        connection,
        select(*recorded).where(
            TOMBSTONES.c.table_name == parent.name, TOMBSTONES.c.deleted_at > since
        ),
    )
    if not deleted:
        return changed, deleted
    remaining = await _keys(connection, select(*columns).where(tuple_(*columns).in_(list(deleted))))
    return changed, deleted - remaining


async def stub_changes(connection: AsyncConnection, since: datetime) -> tuple[set[str], set[str]]:
    """Return the platform integrations whose stored tool list changed, and those whose list went."""
    tools = load.table(INTEGRATION_TOOLS)
    integrations = load.table("integrations")
    without_row = ~tools.c.integration_id.in_(select(integrations.c.integration_id))
    changed = await _scalars(
        connection, select(tools.c.integration_id).where(tools.c.updated_at > since, without_row)
    )
    gone = await _scalars(
        connection,
        select(TOMBSTONES.c.id).where(
            TOMBSTONES.c.table_name == INTEGRATION_TOOLS, TOMBSTONES.c.deleted_at > since
        ),
    )
    remaining = await _scalars(
        connection, select(tools.c.integration_id).where(tools.c.integration_id.in_(gone))
    )
    held = await _scalars(
        connection,
        select(integrations.c.integration_id).where(integrations.c.integration_id.in_(gone)),
    )
    return changed | (gone & remaining) - held, gone - remaining - held


async def export_back(
    target: Database[RawDocument], since: datetime, only: frozenset[str] = frozenset()
) -> Counter[str]:
    """Write every change since since into target; return how many documents each collection got.

    Each batch is written as it is built, so memory stays one batch whatever the window holds.
    only names the collections to export, to resume an interrupted run.
    """
    written: Counter[str] = Counter()
    engine = await get_postgresql_engine()
    for table, spec in sorted(exporters().items()):
        if only and spec.collection not in only:
            continue
        async with engine.connect() as connection:
            changed, deleted = await changed_and_deleted(connection, spec, since)
        if spec.export is None:
            raise UnexportableSpecError(f"{spec.name} cannot be exported back")
        parent = load.table(table)
        collection = target[spec.collection]
        ensure_lookup_index(collection, parent)
        # A changed row exists and a deleted one does not, so no write depends on another's order.
        ids = sorted(changed)
        for start in range(0, len(ids), BATCH):
            documents = await spec.export(ids[start : start + BATCH])
            if documents:
                collection.bulk_write(
                    [
                        ReplaceOne(document_filter(parent, key), document, upsert=True)
                        for key, document in documents.items()
                    ],
                    ordered=False,
                )
        gone = sorted(deleted)
        for start in range(0, len(gone), BATCH):
            collection.bulk_write(
                [DeleteOne(document_filter(parent, key)) for key in gone[start : start + BATCH]],
                ordered=False,
            )
        written[f"{spec.collection} replaced"] += len(changed)
        written[f"{spec.collection} deleted"] += len(deleted)
        print(f"{table}: {len(changed)} replaced, {len(deleted)} deleted", flush=True)
    async with engine.connect() as connection:
        changed_stubs, gone_stubs = await stub_changes(connection, since)
    stub_writes: list[ReplaceOne[RawDocument] | DeleteOne] = []
    for integration_id in sorted(changed_stubs):
        tools = plain(
            [tool.model_dump() for tool in await integration_repository.get_tools(integration_id)]
        )
        stub = {"integration_id": integration_id, "tools": tools}
        stub_writes.append(
            ReplaceOne({"integration_id": integration_id, **STUB}, stub, upsert=True)
        )
    stub_writes += [DeleteOne({"integration_id": i, **STUB}) for i in sorted(gone_stubs)]
    if stub_writes:
        target["integrations"].bulk_write(stub_writes, ordered=True)
    written["integrations tool stubs"] = len(stub_writes)
    return written


def main() -> None:
    parser = argparse.ArgumentParser(prog="db-export-back", description=__doc__)
    parser.add_argument("--since", required=True, help="the cutover time, ISO-8601 with its offset")
    parser.add_argument("--target-uri", required=True, help="the Mongo to write back into")
    parser.add_argument("--target-db", required=True)
    parser.add_argument("--report", type=Path)
    parser.add_argument(
        "--collections", nargs="+", default=[], help="export only these, to resume a stopped run"
    )
    args = parser.parse_args()
    since = parse_iso(args.since, "--since")
    if since is None:
        parser.error("--since is required")
    target: Database[RawDocument] = MongoClient(args.target_uri)[args.target_db]
    written = asyncio.run(
        run_with_postgres(export_back(target, since, frozenset(args.collections)))
    )
    for name, count in sorted(written.items()):
        print(f"  {name}: {count}")
    if args.report is not None:
        args.report.write_text(
            "\n".join(f"{name}\t{count}" for name, count in sorted(written.items()))
        )
