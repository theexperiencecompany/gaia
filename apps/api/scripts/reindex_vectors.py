"""Fill the Postgres vectors of todos, canvases, uploaded files and published integrations under the active model.

Mongo is the source of truth and nothing is copied: a source row with no vector under the
model is embedded with the text the write path embeds, a vector whose source is gone is
pruned. Idempotent and resumable; a model change fills beside the old model's rows.

    uv run python -m scripts.reindex_vectors --dry-run       # counts, tokens, cost; writes nothing
    uv run python -m scripts.reindex_vectors                 # fill and prune
    uv run python -m scripts.reindex_vectors --prune-models  # also drop rows of every other model
"""

import argparse
import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final, cast

from sqlalchemy import CursorResult, delete, func, select
from sqlalchemy.orm import InstrumentedAttribute

from app.core.provider_registration import boot_process
from app.db.postgresql import Base, get_db_session
from app.db.repositories.files import file_repository
from app.db.repositories.integrations import integration_repository
from app.db.repositories.todos import todo_repository
from app.db.vector.public_integration_store import (
    public_integration_text,
    upsert_public_integrations,
)
from app.embeddings.engine import active_model, embed_batch
from app.models.vector_db_models import (
    CanvasEmbedding,
    DocumentEmbedding,
    PublicIntegrationEmbedding,
    TodoEmbedding,
)
from app.services.files.store import build_chunks, replace_file_vectors, stored_summary
from app.services.todo_canvas_storage import canvas_row
from app.utils.canvas_vector_utils import CanvasRow, upsert_canvas_embeddings
from app.utils.todo_vector_utils import create_todo_content_for_embedding, upsert_todo_embeddings
from scripts.reembed_memories import CHARS_PER_TOKEN, PAGE, USD_PER_MILLION_TOKENS, Tally

TODOS: Final = "todos"
CANVASES: Final = "canvases"
DOCUMENTS: Final = "documents"
PUBLIC_INTEGRATIONS: Final = "public_integrations"
# Rows deleted per statement when pruning.
PRUNE_CHUNK: Final = 1000


@dataclass(frozen=True, slots=True)
class VectorTable:
    """A vector table and the columns every fill step reads: the source id, the model and the owner."""

    entity: type[Base]
    id: InstrumentedAttribute[str]
    model: InstrumentedAttribute[str]
    user: InstrumentedAttribute[str] | None = None


TODO_TABLE: Final = VectorTable(
    TodoEmbedding, TodoEmbedding.todo_id, TodoEmbedding.model, TodoEmbedding.user_id
)
CANVAS_TABLE: Final = VectorTable(
    CanvasEmbedding, CanvasEmbedding.todo_id, CanvasEmbedding.model, CanvasEmbedding.user_id
)
DOCUMENT_TABLE: Final = VectorTable(
    DocumentEmbedding, DocumentEmbedding.id, DocumentEmbedding.model, DocumentEmbedding.user_id
)
INTEGRATION_TABLE: Final = VectorTable(
    PublicIntegrationEmbedding,
    PublicIntegrationEmbedding.integration_id,
    PublicIntegrationEmbedding.model,
)
ALL_TABLES: Final = (TODO_TABLE, CANVAS_TABLE, DOCUMENT_TABLE, INTEGRATION_TABLE)


async def _present(table: VectorTable, ids: Sequence[str]) -> set[str]:
    """Which of ids already have a row under the active model."""
    statement = select(table.id).where(table.model == active_model().name, table.id.in_(ids))
    async with get_db_session() as session:
        return set((await session.execute(statement)).scalars())


async def _prune(table: VectorTable, keep: set[str], *, user_id: str | None, dry_run: bool) -> int:
    """Delete the active model's rows whose source is not in keep; return how many are orphans."""
    statement = select(table.id).where(table.model == active_model().name)
    if user_id is not None and table.user is not None:
        statement = statement.where(table.user == user_id)
    async with get_db_session() as session:
        orphans = [i for i in (await session.execute(statement)).scalars() if i not in keep]
        if not dry_run:
            for start in range(0, len(orphans), PRUNE_CHUNK):
                await session.execute(
                    delete(table.entity).where(
                        table.model == active_model().name,
                        table.id.in_(orphans[start : start + PRUNE_CHUNK]),
                    )
                )
            await session.commit()
    return len(orphans)


async def _fill_todos_and_canvases(
    user_id: str | None, *, dry_run: bool
) -> tuple[Tally, Tally, set[str], set[str]]:
    """Walk the todos once: fill the todo vectors and the canvases of tracked todos."""
    todos, canvases = Tally(), Tally()
    todo_ids: set[str] = set()
    canvas_ids: set[str] = set()
    after: str | None = None
    while page := await todo_repository.page_after(after, limit=PAGE, user_id=user_id):
        after = page[-1].id
        todo_ids.update(todo.id for todo in page)
        todos.seen += len(page)
        present = await _present(TODO_TABLE, [t.id for t in page])
        missing = [todo for todo in page if todo.id not in present]
        todos.present += len(page) - len(missing)
        texts = [create_todo_content_for_embedding(todo) for todo in missing]
        todos.embed += len(missing)
        todos.embed_chars += sum(map(len, texts))
        if missing and not dry_run:
            await upsert_todo_embeddings(missing, await embed_batch(texts))
            todos.written += len(missing)

        rows = [row for todo in page if todo.vfs_path and (row := canvas_row(todo)) is not None]
        canvas_ids.update(row.todo_id for row in rows)
        canvases.seen += len(rows)
        present = await _present(CANVAS_TABLE, [row.todo_id for row in rows])
        absent: list[CanvasRow] = [row for row in rows if row.todo_id not in present]
        canvases.present += len(rows) - len(absent)
        canvases.embed += len(absent)
        canvases.embed_chars += sum(len(row.text) for row in absent)
        if absent and not dry_run:
            await upsert_canvas_embeddings(absent, await embed_batch([row.text for row in absent]))
            canvases.written += len(absent)
        print(f"  todos: {todos.written} written, canvases: {canvases.written} written", flush=True)
    return todos, canvases, todo_ids, canvas_ids


async def _fill_documents(user_id: str | None, *, dry_run: bool) -> tuple[Tally, set[str]]:
    """Fill the vectors of every uploaded file; a file missing any chunk is re-indexed whole."""
    tally = Tally()
    chunk_ids: set[str] = set()
    after: str | None = None
    while page := await file_repository.page_after(after, limit=PAGE, user_id=user_id):
        after = page[-1].id
        tally.seen += len(page)
        chunks_by_file = {
            file.file_id: build_chunks(file.file_id, stored_summary(file)) for file in page
        }
        chunk_ids.update(chunk.id for chunks in chunks_by_file.values() for chunk in chunks)
        present = await _present(
            DOCUMENT_TABLE, [chunk.id for chunks in chunks_by_file.values() for chunk in chunks]
        )
        for file in page:
            chunks = chunks_by_file[file.file_id]
            if all(chunk.id in present for chunk in chunks):
                tally.present += 1
                continue
            tally.embed += len(chunks)
            tally.embed_chars += sum(len(chunk.text) for chunk in chunks)
            if not dry_run:
                embeddings = await embed_batch([chunk.text for chunk in chunks])
                await replace_file_vectors(file.user_id, file.file_id, chunks, embeddings)
                tally.written += len(chunks)
        print(f"  documents: {tally.written} written", flush=True)
    return tally, chunk_ids


async def _fill_public_integrations(*, dry_run: bool) -> tuple[Tally, set[str]]:
    """Fill the vector of every published integration."""
    integrations = await integration_repository.list_public_custom()
    ids = [integration.integration_id for integration in integrations]
    present = await _present(INTEGRATION_TABLE, ids)
    missing = [i for i in integrations if i.integration_id not in present]
    texts = [
        public_integration_text(i.name, i.description, [t.model_dump() for t in i.tools])
        for i in missing
    ]
    tally = Tally(
        seen=len(ids),
        present=len(ids) - len(missing),
        embed=len(missing),
        embed_chars=sum(map(len, texts)),
    )
    if missing and not dry_run:
        await upsert_public_integrations(
            [i.integration_id for i in missing], await embed_batch(texts)
        )
        tally.written = len(missing)
    return tally, set(ids)


async def _prune_other_models(*, dry_run: bool) -> int:
    """Delete every row of a model other than the active one; return how many."""
    removed = 0
    async with get_db_session() as session:
        for table in ALL_TABLES:
            stale = table.model != active_model().name
            if dry_run:
                counted = await session.execute(
                    select(func.count()).select_from(table.entity).where(stale)
                )
                removed += counted.scalar_one()
            else:
                result = await session.execute(delete(table.entity).where(stale))
                removed += cast(CursorResult[Any], result).rowcount
        await session.commit()
    return removed


async def run(
    apply: bool, *, user_id: str | None = None, prune_models: bool = False
) -> dict[str, Tally]:
    """Fill and prune every user-data vector of the active model; without apply only measure. A release step."""
    dry_run = not apply
    model = active_model().name
    todos, canvases, todo_ids, canvas_ids = await _fill_todos_and_canvases(user_id, dry_run=dry_run)
    documents, chunk_ids = await _fill_documents(user_id, dry_run=dry_run)
    integrations, integration_ids = (
        await _fill_public_integrations(dry_run=dry_run) if user_id is None else (Tally(), set())
    )
    tallies = {
        TODOS: todos,
        CANVASES: canvases,
        DOCUMENTS: documents,
        PUBLIC_INTEGRATIONS: integrations,
    }
    orphans = {
        TODOS: await _prune(TODO_TABLE, todo_ids, user_id=user_id, dry_run=dry_run),
        CANVASES: await _prune(CANVAS_TABLE, canvas_ids, user_id=user_id, dry_run=dry_run),
        DOCUMENTS: await _prune(DOCUMENT_TABLE, chunk_ids, user_id=user_id, dry_run=dry_run),
    }
    if user_id is None:
        orphans[PUBLIC_INTEGRATIONS] = await _prune(
            INTEGRATION_TABLE, integration_ids, user_id=None, dry_run=dry_run
        )

    price = USD_PER_MILLION_TOKENS.get(model, 0.0)
    print(f"model={model} dry_run={dry_run}")
    for name, tally in tallies.items():
        tokens = tally.embed_chars // CHARS_PER_TOKEN
        print(
            f"{name}: seen={tally.seen} present={tally.present} embed={tally.embed} "
            f"written={tally.written} orphans={orphans.get(name, 0)} est_tokens={tokens} "
            f"est_usd={tokens * price / 1_000_000:.4f}"
        )
    if prune_models:
        print(
            f"other-model rows {'to drop' if dry_run else 'dropped'}: {await _prune_other_models(dry_run=dry_run)}"
        )
    return tallies


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--dry-run", action="store_true", help="measure only; write nothing")
    parser.add_argument("--user-id", help="only this user's vectors (default: everything)")
    parser.add_argument(
        "--prune-models", action="store_true", help="also delete rows of every other model"
    )
    args = parser.parse_args()
    boot_process()
    await run(not args.dry_run, user_id=args.user_id, prune_models=args.prune_models)


if __name__ == "__main__":
    asyncio.run(main())
