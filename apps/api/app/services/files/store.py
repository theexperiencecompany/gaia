"""Durable and indexed storage for uploaded files.

Three backends, one per concern:
- The blob store (app.services.blob_store) — the durable blob copy.
- Postgres (via file_repository) — authoritative file metadata + summary.
- Postgres document_embeddings — the vector index powering search_uploaded_files.

Vector writes are best-effort: a failure degrades search but must never fail
the upload, so the blob + metadata are still persisted; reindex_vectors repairs it.
"""

from app.db.repositories.files import file_repository
from app.db.vector.document_vectors import DocumentChunk, delete_file_vectors, replace_file_vectors
from app.embeddings.engine import embed_batch
from app.models.files_models import DocumentSummaryModel, FileDocument
from app.services.files.summaries import GeneratedSummary
from shared.py.wide_events import log


async def insert_metadata(document: FileDocument) -> None:
    """Persist a file's metadata document."""
    await file_repository.create(document)


def stored_summary(document: FileDocument) -> GeneratedSummary | None:
    """Rebuild the summary a file was indexed from out of its stored document; None when it has none."""
    pages = document.page_wise_summary
    if isinstance(pages, list):
        return [DocumentSummaryModel.model_validate(page) for page in pages]
    if isinstance(pages, dict):
        return DocumentSummaryModel.model_validate(pages)
    return document.description


def build_chunks(file_id: str, summary: GeneratedSummary | None) -> list[DocumentChunk]:
    """Turn a summary into the chunks to embed.

    Multi-page documents get one chunk per page, keyed by file and page number;
    everything else is a single chunk keyed by file_id. Empty text is not indexed.
    """
    if isinstance(summary, list):
        chunks = [
            DocumentChunk(
                f"{file_id}:{page.data.page_number}", file_id, page.data.page_number, page.summary
            )
            for page in summary
        ]
    elif summary is not None:
        text = summary if isinstance(summary, str) else summary.summary
        chunks = [DocumentChunk(file_id, file_id, None, text)]
    else:
        chunks = []
    return [chunk for chunk in chunks if chunk.text.strip()]


async def index_file(file_id: str, user_id: str, summary: GeneratedSummary) -> None:
    """Replace a file's vectors with its summary's. Best-effort: logs and swallows failures."""
    try:
        chunks = build_chunks(file_id, summary)
        embeddings = await embed_batch([chunk.text for chunk in chunks]) if chunks else []
        await replace_file_vectors(user_id, file_id, chunks, embeddings)
        log.info("[files] indexed in vector store", file_id=file_id, documents_count=len(chunks))
    except Exception as e:
        log.error(
            "[files] failed to index in vector store",
            file_id=file_id,
            error=str(e),
            error_type=type(e).__name__,
            user_id=user_id,
            exc_info=True,
        )


async def delete_from_index(file_id: str) -> None:
    """Best-effort removal of every vector row of a file."""
    try:
        await delete_file_vectors(file_id)
        log.info("[files] removed from vector store", file_id=file_id)
    except Exception as e:
        log.warning(
            "[files] failed to remove from vector store",
            file_id=file_id,
            error=str(e),
            error_type=type(e).__name__,
        )
