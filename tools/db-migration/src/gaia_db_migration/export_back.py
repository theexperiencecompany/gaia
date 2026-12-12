"""Write every Postgres row changed since cutover back into Mongo, in the old shape: mise db:export-back.

The rollback path for the four weeks Mongo stays: a document the change log (row_changes) names
since --since is rebuilt through the app's repository and replaced in Mongo when its parent row
exists, and deleted when it does not. Mongo then holds what Postgres does, so the previous image
can run on it. Nothing is written to Postgres.
"""

import argparse
import asyncio
from collections import Counter
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from pymongo import ASCENDING, DeleteOne, MongoClient, ReplaceOne
from pymongo.collection import Collection
from pymongo.database import Database
from sqlalchemy import Column, Table, and_, cast, exists, select
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db.postgresql import get_postgresql_engine, run_with_postgres
from app.db.repositories.integrations import integration_repository
from app.db.tables.rollback_log import RowChangeRow
from gaia_db_migration import load
from gaia_db_migration.build import mongo_id, plain
from gaia_db_migration.load import DocumentKey, document_key
from gaia_db_migration.mapping import SPECS
from gaia_db_migration.mapping.integrations import STUB
from gaia_db_migration.normalise import parse_iso
from gaia_db_migration.source import RawDocument
from gaia_db_migration.spec import CollectionSpec

CHANGES = RowChangeRow.__table__
ID = "id"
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


async def changed_and_deleted(
    connection: AsyncConnection,
    tables: Sequence[str],
    key: Sequence[Column[str]],
    since: datetime,
) -> tuple[set[DocumentKey], set[DocumentKey]]:
    """Return the documents the change log names since since for any of tables: (existing, gone).

    key is the parent's columns naming a document; existing ones have a parent row.
    """
    # A key that includes the owner reads it off the entry beside the document id.
    recorded = (CHANGES.c.user_id, CHANGES.c.id) if len(key) == 2 else (CHANGES.c.id,)
    logged = (
        select(*recorded)
        .where(CHANGES.c.table_name.in_(tables), CHANGES.c.changed_at >= since)
        .distinct()
        .subquery()
    )
    present = exists().where(
        and_(
            *(
                column == cast(logged.c[entry.name], column.type)
                for column, entry in zip(key, recorded, strict=True)
            )
        )
    )
    existing: set[DocumentKey] = set()
    gone: set[DocumentKey] = set()
    for *values, found in await connection.execute(select(*logged.c, present)):
        (existing if found else gone).add(tuple(str(value) for value in values))
    return existing, gone


async def stub_changes(connection: AsyncConnection, since: datetime) -> tuple[set[str], set[str]]:
    """Return the platform integrations whose stored tool list changed, and those whose list went."""
    tools = load.table(INTEGRATION_TOOLS)
    existing, gone = await changed_and_deleted(
        connection, (INTEGRATION_TOOLS,), (tools.c.integration_id,), since
    )
    integrations = load.table("integrations")
    logged = [integration_id for (integration_id,) in existing | gone]
    held = {
        str(value)
        for value in (
            await connection.execute(
                select(integrations.c.integration_id).where(
                    integrations.c.integration_id.in_(logged)
                )
            )
        ).scalars()
    }
    return (
        {integration_id for (integration_id,) in existing} - held,
        {integration_id for (integration_id,) in gone} - held,
    )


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
        parent = load.table(table)
        parent_key = [parent.c[name] for name in document_key(parent)]
        async with engine.connect() as connection:
            changed, deleted = await changed_and_deleted(connection, spec.tables, parent_key, since)
        if spec.export is None:
            raise UnexportableSpecError(f"{spec.name} cannot be exported back")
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
