"""FileService — the single entry point for user-uploaded-file operations.

Each public method orchestrates the concern-specific helpers (store, sandbox,
summaries) into one readable flow. Durable storage (the blob store) and metadata
(Postgres) are authoritative; vector indexing and the sandbox mirror are best-effort.
"""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from urllib.parse import unquote
import uuid

from fastapi import HTTPException, UploadFile

from app.agents.workspace.paths import USER_UPLOADED_DIRNAME
from app.constants.cache import FILES_CACHE_PATTERN
from app.constants.files import BlobKind
from app.db.repositories.files import file_repository
from app.db.unit_of_work import current_unit, unit_of_work
from app.decorators.caching import CacheInvalidator
from app.models.files_models import FileDocument, FileUpdate, PageWiseSummary
from app.models.message_models import FileData as MessageFileData
from app.schemas.file import FileDeletedResponse, UpdateFileRequest
from app.services.analytics_service import capture
from app.services.blob_store import blob_store
from app.services.files.file_utils import generate_file_summary
from app.services.files.sandbox import (
    UploadMirror,
    delete_upload,
    mirror_upload,
    workspace_upload_name,
    write_summary_sidecar,
)
from app.services.files.store import index_file
from app.services.files.summaries import (
    process_summary,
    render_summary_markdown,
)
from app.services.storage import session_root
from app.utils.upload_validation import validate_upload
from shared.py.analytics import UserId
from shared.py.analytics.catalog.chat import ChatFileUploaded
from shared.py.wide_events import FileContext, log


@dataclass(frozen=True, slots=True)
class _PreparedUpload:
    """Validated bytes + identity for one upload, derived once and threaded through the flow."""

    file_id: str
    filename: str
    content: bytes
    content_type: str
    resource_type: str

    @property
    def size_bytes(self) -> int:
        return len(self.content)

    @property
    def public_id(self) -> str:
        return f"file_{self.file_id}_{self.filename.replace(' ', '_')}"


def _page_count(page_wise_summary: PageWiseSummary) -> int:
    if isinstance(page_wise_summary, list):
        return len(page_wise_summary)
    return 1 if page_wise_summary else 0


@dataclass
class _UploadSummary:
    """AI summary for one upload: a short description plus per-page details."""

    description: str | None
    page_wise_summary: PageWiseSummary


def _log_upload_context(
    upload: _PreparedUpload,
    conversation_id: str | None,
    summary: _UploadSummary,
) -> None:
    log.set(
        file=FileContext(
            operation="upload",
            file_id=upload.file_id,
            content_type=upload.content_type,
            size_bytes=upload.size_bytes,
            conversation_id=conversation_id or "",
            has_summary=bool(summary.description),
            page_count=_page_count(summary.page_wise_summary),
        )
    )


def _build_file_metadata(
    upload: _PreparedUpload,
    *,
    user_id: str,
    url: str,
    summary: _UploadSummary,
    sandbox_path: str | None,
    conversation_id: str | None,
) -> FileDocument:
    """Assemble the authoritative database document for an uploaded file."""
    now = datetime.now(UTC)
    return FileDocument(
        file_id=upload.file_id,
        filename=upload.filename,
        type=upload.content_type,
        size=upload.size_bytes,
        url=url,
        public_id=upload.public_id,
        user_id=user_id,
        description=summary.description,
        page_wise_summary=summary.page_wise_summary,
        sandbox_path=sandbox_path,
        conversation_id=conversation_id,
        created_at=now,
        updated_at=now,
    )


class FileService:
    """Lifecycle of user-uploaded files: upload, summarize, index, search context, delete, update."""

    @staticmethod
    @CacheInvalidator(key_patterns=[FILES_CACHE_PATTERN])
    async def upload(
        file: UploadFile,
        user_id: str,
        conversation_id: str | None = None,
        content_length: int | None = None,
    ) -> FileDocument:
        """Validate, store, summarize, and mirror an upload into the session.

        The blob store + Postgres (metadata) always persist. The summary, the
        vector index, and the sandbox copy + .summary.md sidecar are layered on
        top; the latter two need JuiceFS and degrade gracefully without it.
        """
        store = blob_store()
        store.ensure_ready()
        content, content_type, resource_type = await validate_upload(
            file=file, content_length=content_length
        )
        upload = _PreparedUpload(
            file_id=str(uuid.uuid4()),
            # validate_upload() guarantees a filename; narrow the type without an assert (bandit B101).
            # React Native percent-encodes it, and browsers do for quotes (RFC 7578).
            filename=unquote(file.filename or ""),  # pragma: no mutate -- never empty here
            content=content,
            content_type=content_type,
            resource_type=resource_type,
        )
        log.info(
            "[files] upload start",
            file_id=upload.file_id,
            filename=upload.filename,
            content_type=content_type,
        )

        # pragma: no mutate start — an empty path and None both skip the workspace delete
        sandbox_path: str | None = None
        # pragma: no mutate end
        row_created = False
        try:
            # 1. Durable blob + AI content summary, in parallel.
            blob_url, generated_summary = await asyncio.gather(
                store.put(
                    user_id,
                    upload.public_id,
                    upload.content,
                    resource_type=resource_type,
                    kind=BlobKind.CHAT_UPLOAD,
                    content_type=content_type,
                ),
                generate_file_summary(
                    file_content=upload.content,
                    content_type=content_type,
                    filename=upload.filename,
                    user_id=user_id,
                ),
            )
            description, page_wise_summary = process_summary(generated_summary)
            summary = _UploadSummary(description=description, page_wise_summary=page_wise_summary)
            _log_upload_context(upload, conversation_id, summary)

            # 2. Mirror into the session workspace + summary sidecar (best-effort; needs JuiceFS).
            sandbox_path = (
                await mirror_upload(
                    user_id=user_id,
                    conversation_id=conversation_id,
                    upload=UploadMirror(
                        file_id=upload.file_id,
                        filename=upload.filename,
                        content=upload.content,
                        content_type=content_type,
                        description=description,
                        page_wise_summary=page_wise_summary,
                    ),
                )
                if conversation_id
                else None
            )

            # 3. Persist authoritative metadata + vector index (both Postgres).
            metadata = _build_file_metadata(
                upload,
                user_id=user_id,
                url=blob_url,
                summary=summary,
                sandbox_path=sandbox_path,
                conversation_id=conversation_id,
            )
            # The vectors reference the file row, so they are written after it.
            await file_repository.create(metadata)
            row_created = True
            await index_file(file_id=upload.file_id, user_id=user_id, summary=generated_summary)
            log.info("[files] upload complete file_id", file_id=upload.file_id)

            capture(
                UserId(user_id),
                ChatFileUploaded(
                    size_bytes=upload.size_bytes,
                    resource_type=upload.resource_type,
                    content_type=upload.content_type,
                ),
            )

            return metadata
        except HTTPException:
            raise
        except Exception as e:
            if not row_created:
                await FileService._discard_unreferenced_upload(
                    user_id, upload, conversation_id, sandbox_path
                )
            log.error(
                "[files] upload failed file_id",
                file_id=upload.file_id,
                error=str(e),
                error_type=type(e).__name__,
                user_id=user_id,
                conversation_id=conversation_id,
                exc_info=True,
            )
            raise HTTPException(status_code=500, detail=f"Failed to upload file: {e!s}") from e

    @staticmethod
    async def _discard_unreferenced_upload(
        user_id: str,
        upload: _PreparedUpload,
        conversation_id: str | None,
        sandbox_path: str | None,
    ) -> None:
        """Remove the blob and workspace copy of an upload whose row was never stored: nothing else references them."""
        await blob_store().delete(user_id, upload.public_id)
        if sandbox_path and conversation_id:
            await delete_upload(
                user_id=user_id,
                conversation_id=conversation_id,
                name=Path(sandbox_path).name,
            )

    @staticmethod
    async def get_uploads(
        file_ids: list[str], user_id: str, conversation_id: str | None
    ) -> list[MessageFileData]:
        """Return this turn's uploads as server-owned context, in request order.

        Postgres is authoritative here: filename, summary, mimetype and workspace
        path all come from the stored document, never from the inbound payload.
        Files the user does not own, or that belong to another conversation,
        are omitted; an upload not yet attached to any is this turn's to attach.
        """
        if not file_ids:
            return []

        documents = await file_repository.find_by_ids_for_user(file_ids, user_id)
        by_id = {document.file_id: document for document in documents}
        return [
            MessageFileData(
                fileId=document.file_id,
                url=document.url,
                filename=document.filename,
                type=document.type,
                description=document.description,
                sandbox_path=document.sandbox_path,
            )
            for file_id in dict.fromkeys(file_ids)
            if (document := by_id.get(file_id)) is not None
            and document.conversation_id in (None, conversation_id)
        ]

    @staticmethod
    async def list_conversation_files(conversation_id: str, user_id: str) -> list[MessageFileData]:
        """Every file uploaded in a conversation, as FileData carrying its summary.

        Lets the executor surface the conversation's uploads from only the
        conversation id (it never sees the request payload).
        """
        documents = await file_repository.find_for_conversation(conversation_id, user_id)
        return [
            MessageFileData(
                fileId=document.file_id,
                url=document.url,
                filename=document.filename,
                type=document.type,
                description=document.description,
                sandbox_path=document.sandbox_path,
            )
            for document in documents
        ]

    @staticmethod
    @CacheInvalidator(key_patterns=[FILES_CACHE_PATTERN])
    async def delete(file_id: str, user_id: str | None) -> FileDeletedResponse:
        """Delete a file from Postgres, the blob store, and the vector index."""
        log.info("[files] delete start file_id", file_id=file_id)
        if user_id is None:
            raise HTTPException(status_code=400, detail="User ID is required")
        log.set(file=FileContext(operation="delete", file_id=file_id))

        file_data = await file_repository.get_by_file_id(file_id, user_id)
        if not file_data:
            log.warning("[files] delete: file not found for user", file_id=file_id, user_id=user_id)
            raise HTTPException(status_code=404, detail="File not found")

        # The row goes last: a failed blob or workspace delete fails the request with the row
        # intact, so the retry finds the file again, and neither delete leaves an unreachable orphan.
        public_id = file_data.public_id
        if public_id:
            await blob_store().delete(user_id, public_id)
        else:
            log.warning(
                "[files] delete: file has no public_id; skipping blob delete",
                file_id=file_id,
                user_id=user_id,
            )

        if file_data.sandbox_path and file_data.conversation_id:
            await delete_upload(
                user_id=user_id,
                conversation_id=file_data.conversation_id,
                name=Path(file_data.sandbox_path).name,
            )

        if not await file_repository.delete_by_file_id(file_id, user_id):
            raise HTTPException(status_code=404, detail="File not found")
        log.info("[files] delete complete file_id", file_id=file_id)

        return FileDeletedResponse(
            message="File deleted successfully",
            file_id=file_id,
            filename=file_data.filename,
        )

    @staticmethod
    @CacheInvalidator(key_patterns=[FILES_CACHE_PATTERN])
    async def update(
        file_id: str,
        user_id: str,
        update_data: UpdateFileRequest,
        conversation_id: str | None = None,
    ) -> FileDocument:
        """Update display metadata and keep the workspace sidecar in sync."""
        log.info("[files] update start file_id", file_id=file_id)
        log.set(file=FileContext(operation="update", file_id=file_id))

        file_data = await file_repository.get_by_file_id(file_id, user_id)
        if not file_data:
            raise HTTPException(status_code=404, detail="File not found")

        conversation_id = conversation_id or file_data.conversation_id

        # UpdateFileRequest declares the only client-editable fields, so a client
        # can never mass-assign protected ones (user_id, …).
        update = FileUpdate.model_validate(update_data.model_dump(exclude_none=True))

        # The touch_updated_at trigger stamps updated_at.
        updated_file = await file_repository.apply_metadata_update(
            file_id, user_id=user_id, update=update
        )
        if not updated_file:
            raise HTTPException(status_code=404, detail="File not found after update")

        if (
            conversation_id
            and updated_file.sandbox_path
            and (update.filename is not None or update.description is not None)
        ):
            if updated_file.description or updated_file.page_wise_summary:
                await write_summary_sidecar(
                    user_id=user_id,
                    conversation_id=conversation_id,
                    safe_filename=Path(updated_file.sandbox_path).name,
                    summary_md=render_summary_markdown(
                        filename=updated_file.filename,
                        content_type=updated_file.type,
                        description=updated_file.description,
                        page_wise_summary=updated_file.page_wise_summary,
                    ),
                )

        if update.description is not None:
            await index_file(file_id=file_id, user_id=user_id, summary=update.description)

        log.info("[files] update complete file_id", file_id=file_id)
        return updated_file

    @staticmethod
    @unit_of_work
    async def attach_uploads(
        file_ids: Sequence[str],
        user_id: str,
        conversation_id: str,
    ) -> None:
        """Scope this turn's uploads to the conversation, then mirror them on disk once that commits.

        The scoping joins the caller's unit (the append that proved the conversation exists); the
        mirror is network and filesystem I/O, so it runs after the commit, never under a row lock.
        Idempotent, and the blob is located from the stored row, never the request.
        """
        unique_ids = list(dict.fromkeys(file_ids))
        if not unique_ids:
            return

        log.info(
            "[files] attaching upload(s) to conversation",
            file_count=len(unique_ids),
            conversation_id=conversation_id,
        )
        uow = current_unit()
        scoped = await asyncio.gather(
            *(FileService._scope_one(file_id, user_id, conversation_id) for file_id in unique_ids)
        )
        documents = [document for document in scoped if document is not None]
        if documents:
            uow.after_commit(partial(FileService._mirror_all, documents, user_id, conversation_id))

    @staticmethod
    async def _scope_one(file_id: str, user_id: str, conversation_id: str) -> FileDocument | None:
        """Stamp one upload with its conversation; None when it is not this conversation's to mirror."""
        document = await file_repository.get_by_file_id(file_id, user_id)
        if document is None:
            log.warning(
                "[files] attach: file not found for user",
                file_id=file_id,
                user_id=user_id,
                conversation_id=conversation_id,
            )
            return None

        if document.conversation_id not in (None, conversation_id):
            log.warning(
                "[files] attach: file belongs to another conversation",
                file_id=file_id,
                file_conversation_id=document.conversation_id,
                conversation_id=conversation_id,
                user_id=user_id,
            )
            return None

        try:
            workspace_upload_name(file_id, document.filename)
        except ValueError as e:
            log.warning(
                "[files] attach: skipping file, unsafe filename",
                file_id=file_id,
                filename=document.filename,
                error=str(e),
                user_id=user_id,
                conversation_id=conversation_id,
            )
            return None

        if document.conversation_id != conversation_id:
            await file_repository.apply_metadata_update(
                file_id, user_id=user_id, update=FileUpdate(conversation_id=conversation_id)
            )
        return document

    @staticmethod
    async def _mirror_all(
        documents: Sequence[FileDocument], user_id: str, conversation_id: str
    ) -> None:
        await asyncio.gather(
            *(FileService._mirror_one(document, user_id, conversation_id) for document in documents)
        )

    @staticmethod
    async def _mirror_one(document: FileDocument, user_id: str, conversation_id: str) -> None:
        """Mirror one scoped upload into the session workspace and record where it landed.

        Nothing retries a failed mirror but a resend of the same file, so a failure is an error.
        """
        file_id = document.file_id
        relative_path = (
            f"{USER_UPLOADED_DIRNAME}/{workspace_upload_name(file_id, document.filename)}"
        )
        if document.conversation_id == conversation_id and document.sandbox_path:
            mirrored = session_root(user_id, conversation_id) / relative_path
            if await asyncio.to_thread(mirrored.exists):
                return

        try:
            if not document.public_id:
                raise FileNotFoundError(f"file {file_id} has no stored blob")
            content = await blob_store().read(user_id, document.public_id, document.url)
        except Exception as e:  # the message stands without the mirror; the agent sees no path
            log.error(
                "[files] attach: download failed",
                file_id=file_id,
                filename=document.filename,
                error=str(e),
                error_type=type(e).__name__,
                user_id=user_id,
                conversation_id=conversation_id,
            )
            return

        sandbox_path = await mirror_upload(
            user_id=user_id,
            conversation_id=conversation_id,
            upload=UploadMirror(
                file_id=file_id,
                filename=document.filename,
                content=content,
                content_type=document.type,
                description=document.description,
                page_wise_summary=document.page_wise_summary,
            ),
        )
        if sandbox_path is not None:
            await file_repository.apply_metadata_update(
                file_id,
                user_id=user_id,
                update=FileUpdate(conversation_id=conversation_id, sandbox_path=sandbox_path),
            )
