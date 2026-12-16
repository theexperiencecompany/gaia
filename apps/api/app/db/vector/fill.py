"""Fill the Postgres vectors of todos, canvases, uploaded files and published integrations under the active model.

The source tables are the truth and nothing is copied: a source row with no vector under the
model is embedded with the text the write path embeds. Idempotent and resumable; a model
change fills beside the old model's rows. Pruning the vectors of deleted sources is opt-in,
because a vector written while the walk runs would read as an orphan.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Final

from sqlalchemy import delete, select
from sqlalchemy.orm import InstrumentedAttribute
from sqlalchemy.sql.expression import SQLColumnExpression

from app.constants.log_tags import LogTag
from app.db.postgresql import Base, get_db_session
from app.db.repositories.files import file_repository
from app.db.repositories.integrations import integration_repository
from app.db.repositories.todos import todo_repository
from app.db.tables.vectors import (
    CanvasEmbedding,
    DocumentEmbedding,
    PublicIntegrationEmbedding,
    TodoEmbedding,
)
from app.db.vector.canvas_vectors import CanvasRow, upsert_canvas_embeddings
from app.db.vector.document_vectors import replace_file_vectors
from app.db.vector.public_integration_store import (
    public_integration_text,
    upsert_public_integrations,
)
from app.db.vector.todo_vectors import create_todo_content_for_embedding, upsert_todo_embeddings
from app.embeddings.engine import active_model, embed_batch
from app.embeddings.fill import PAGE, Tally
from app.models.files_models import FileDocument
from app.models.todo_models import TodoDocument
from app.services.files.store import build_chunks, stored_summary
from app.services.todo_canvas_storage import canvas_row
from shared.py.wide_events import log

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
    user: SQLColumnExpression[str] | None = None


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


@dataclass
class UserVectorFill:
    """What a fill measured and wrote per source, and the orphan vectors a prune found."""

    tallies: dict[str, Tally]
    orphans: dict[str, int] = field(default_factory=dict)


async def _present(table: VectorTable, ids: Sequence[str]) -> set[str]:
    """Which of ids already have a row under the active model."""
    statement = select(table.id).where(table.model == active_model().name, table.id.in_(ids))
    async with get_db_session() as session:
        return set((await session.execute(statement)).scalars())


async def _prune(table: VectorTable, keep: set[str], *, user_id: str | None, dry_run: bool) -> int:
    """Delete the active model's rows whose source is not in keep; return how many are orphans."""
    statement = select(table.id).where(table.model == active_model().name)
    owner = table.user
    if user_id is not None and owner is not None:
        statement = statement.where(owner == user_id)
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


async def _todo_page(
    after: str | None, user_id: str | None, *, only_missing: bool
) -> list[TodoDocument]:
    if only_missing:
        return await todo_repository.page_lacking_vectors(
            after, limit=PAGE, user_id=user_id, model=active_model().name
        )
    return await todo_repository.page_after(after, limit=PAGE, user_id=user_id)


async def _file_page(
    after: str | None, user_id: str | None, *, only_missing: bool
) -> list[FileDocument]:
    if only_missing:
        return await file_repository.page_lacking_vectors(
            after, limit=PAGE, user_id=user_id, model=active_model().name
        )
    return await file_repository.page_after(after, limit=PAGE, user_id=user_id)


async def _fill_todos_and_canvases(
    user_id: str | None, *, dry_run: bool, only_missing: bool
) -> tuple[Tally, Tally, set[str], set[str]]:
    """Walk the todos once: fill the todo vectors and the canvases of tracked todos."""
    todos, canvases = Tally(), Tally()
    todo_ids: set[str] = set()
    canvas_ids: set[str] = set()
    after: str | None = None
    while page := await _todo_page(after, user_id, only_missing=only_missing):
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
        log.info(
            f"{LogTag.VECTOR} fill progress",
            todos_written=todos.written,
            canvases_written=canvases.written,
        )
    return todos, canvases, todo_ids, canvas_ids


async def _fill_documents(
    user_id: str | None, *, dry_run: bool, only_missing: bool
) -> tuple[Tally, set[str]]:
    """Fill the vectors of every uploaded file; a file missing any chunk is re-indexed whole."""
    tally = Tally()
    chunk_ids: set[str] = set()
    after: str | None = None
    while page := await _file_page(after, user_id, only_missing=only_missing):
        after = page[-1].file_id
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
        log.info(f"{LogTag.VECTOR} fill progress", documents_written=tally.written)
    return tally, chunk_ids


async def _fill_public_integrations(*, dry_run: bool) -> tuple[Tally, set[str]]:
    """Fill the vector of every published integration."""
    integrations = await integration_repository.list_public_custom()
    ids = [integration.integration_id for integration in integrations]
    present = await _present(INTEGRATION_TABLE, ids)
    missing = [i for i in integrations if i.integration_id not in present]
    texts = [public_integration_text(i.name, i.description, i.tools) for i in missing]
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


async def fill_user_vectors(
    *,
    apply: bool,
    user_id: str | None = None,
    prune_orphans: bool = False,
    only_missing: bool = False,
) -> UserVectorFill:
    """Fill the missing user-data vectors of the active model; without apply only measure.

    only_missing reads just the rows that lack a vector, so the tallies count those alone; a
    prune needs every source row, so it refuses only_missing.
    """
    if prune_orphans and only_missing:
        raise ValueError("a prune needs every source row; it cannot walk only the missing ones")
    dry_run = not apply
    todos, canvases, todo_ids, canvas_ids = await _fill_todos_and_canvases(
        user_id, dry_run=dry_run, only_missing=only_missing
    )
    documents, chunk_ids = await _fill_documents(
        user_id, dry_run=dry_run, only_missing=only_missing
    )
    integrations, integration_ids = (
        await _fill_public_integrations(dry_run=dry_run) if user_id is None else (Tally(), set())
    )
    result = UserVectorFill(
        {
            TODOS: todos,
            CANVASES: canvases,
            DOCUMENTS: documents,
            PUBLIC_INTEGRATIONS: integrations,
        }
    )
    if prune_orphans:
        result.orphans = {
            TODOS: await _prune(TODO_TABLE, todo_ids, user_id=user_id, dry_run=dry_run),
            CANVASES: await _prune(CANVAS_TABLE, canvas_ids, user_id=user_id, dry_run=dry_run),
            DOCUMENTS: await _prune(DOCUMENT_TABLE, chunk_ids, user_id=user_id, dry_run=dry_run),
        }
        if user_id is None:
            result.orphans[PUBLIC_INTEGRATIONS] = await _prune(
                INTEGRATION_TABLE, integration_ids, user_id=None, dry_run=dry_run
            )
    return result
