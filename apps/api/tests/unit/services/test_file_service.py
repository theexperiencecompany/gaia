"""Unit tests for the files service package.

Covers the FileService upload/update/delete flows plus the store/summaries
helpers they orchestrate. External boundaries (Cloudinary, Postgres and pgvector,
the JuiceFS sandbox mirror, the summary LLM) are mocked at the same seams the
production code uses.
"""

from collections.abc import Generator, Iterator
import contextlib
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, call, patch
from uuid import UUID

from fastapi import HTTPException
import pytest

from app.config.settings import settings
from app.constants.files import BlobKind
from app.models.files_models import (
    DocumentPageModel,
    DocumentSummaryModel,
    FileDocument,
    FileUpdate,
    PageWiseSummary,
)
from app.schemas.file import UpdateFileRequest
from app.services.blob_store import LocalBlobMeta
from app.services.files.sandbox import UploadMirror
from app.services.files.service import (
    FileService,
    _log_upload_context,
    _PreparedUpload,
    _UploadSummary,
)
from app.services.files.store import (
    build_chunks,
    index_file,
    stored_summary,
)
from app.services.files.summaries import process_summary, render_summary_markdown
from app.utils.errors import AppError
from app.utils.upload_validation import MAX_UPLOAD_BYTES
from shared.py.analytics import UserId
from shared.py.analytics.catalog.chat import ChatFileUploaded
from shared.py.wide_events import FileContext
from tests.helpers import at, last_await

pytestmark = pytest.mark.usefixtures("cloudinary_configured")

USER_ID = "6812f0b3c9a14e2b7d5a91cc"


def _file_doc(**overrides: object) -> FileDocument:
    """Build a stored file document as the repository returns it."""
    data: dict[str, object] = {
        "id": "0" * 24,
        "file_id": "f-1",
        "user_id": USER_ID,
        "filename": "doc.pdf",
        "type": "application/pdf",
        "size": 10,
        "url": "https://cdn.example/doc.pdf",
        "public_id": "pub-id",
        "description": "desc",
        "created_at": datetime(2025, 1, 1, tzinfo=UTC),
        "updated_at": datetime(2025, 1, 1, tzinfo=UTC),
    }
    data.update(overrides)
    return FileDocument.model_validate(data)


# The caching decorators import delete_cache/get_cache/set_cache from
# app.decorators.caching, so patches must target that module.
PATCH_DELETE_CACHE = "app.decorators.caching.delete_cache"

# Valid magic bytes for the application/pdf allowlist entry.
PDF_HEADER = b"%PDF-"


def _pdf_bytes(total_size: int = 100) -> bytes:
    return PDF_HEADER + b"x" * (total_size - len(PDF_HEADER))


def _upload_file_mock(
    filename: str | None = "report.pdf",
    content_type: str | None = "application/pdf",
    content: bytes | None = None,
) -> MagicMock:
    file = MagicMock()
    file.filename = filename
    file.content_type = content_type
    file.read = AsyncMock(return_value=content if content is not None else _pdf_bytes())
    return file


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _no_analytics() -> Iterator[None]:
    """Neutralize analytics captures for tests not asserting on them.

    capture resolves the PostHog provider at call time, which is not
    registered in this test module's import chain — capture-specific tests
    patch the call explicitly and assert on it.
    """
    with patch("app.services.files.service.capture"):
        yield


@pytest.fixture
def mock_file_repo() -> Iterator[AsyncMock]:
    repo = AsyncMock()
    with patch("app.services.files.service.file_repository", repo):
        yield repo


@pytest.fixture
def mock_cloudinary_upload() -> Iterator[MagicMock]:
    with patch("app.services.blob_store.cloudinary.uploader.upload") as mock_upload:
        yield mock_upload


@pytest.fixture
def mock_cloudinary_destroy() -> Iterator[MagicMock]:
    with patch("app.services.blob_store.cloudinary.uploader.destroy") as mock_destroy:
        yield mock_destroy


@pytest.fixture
def mock_vector_index() -> Iterator[tuple[AsyncMock, AsyncMock]]:
    """Fake the embedder and the vector-row writer; yields (embed_batch, replace_file_vectors)."""
    with (
        patch(
            "app.services.files.store.embed_batch",
            AsyncMock(side_effect=lambda texts: [[0.1, 0.2] for _ in texts]),
        ) as embed,
        patch("app.services.files.store.replace_file_vectors", new_callable=AsyncMock) as replace,
    ):
        yield embed, replace


@pytest.fixture
def mock_sandbox_mirror() -> Iterator[tuple[AsyncMock, AsyncMock]]:
    """Mock the JuiceFS projection boundary used by FileService.upload."""
    with (
        patch(
            "app.services.files.service.mirror_upload",
            new_callable=AsyncMock,
            return_value="/workspace/user-uploaded/report.pdf",
        ) as mock_mirror,
        patch(
            "app.services.files.service.write_summary_sidecar",
            new_callable=AsyncMock,
        ) as mock_sidecar,
    ):
        yield mock_mirror, mock_sidecar


@pytest.fixture
def sample_document_summary_model() -> DocumentSummaryModel:
    return DocumentSummaryModel(
        data=DocumentPageModel(page_number=1, content="Page 1 content"),
        summary="Summary of page 1",
    )


@pytest.fixture
def sample_document_summary_list() -> list[DocumentSummaryModel]:
    return [
        DocumentSummaryModel(
            data=DocumentPageModel(page_number=1, content="Page 1 content"),
            summary="Summary of page 1. ",
        ),
        DocumentSummaryModel(
            data=DocumentPageModel(page_number=2, content="Page 2 content"),
            summary="Summary of page 2. ",
        ),
    ]


@contextlib.contextmanager
def _summary(value: object) -> Generator[AsyncMock]:
    with patch(
        "app.services.files.service.generate_file_summary",
        new_callable=AsyncMock,
        return_value=value,
    ) as mock_summary:
        yield mock_summary


# ---------------------------------------------------------------------------
# FileService.upload
# ---------------------------------------------------------------------------


class TestFileServiceUpload:
    async def test_without_cloudinary_refuses_with_the_fix_before_any_work(
        self, mock_file_repo, mock_cloudinary_upload
    ):
        file = _upload_file_mock()
        with (
            patch("app.services.cloudinary_config.providers.get", return_value=None),
            patch("app.services.files.service.generate_file_summary") as summarize,
            pytest.raises(AppError) as raised,
        ):
            await FileService.upload(file=file, user_id=USER_ID, conversation_id="conv-1")

        assert raised.value.status_code == 503
        assert raised.value.code == "file_storage_not_configured"
        assert "not set up on this instance" in raised.value.message
        assert "CLOUDINARY_CLOUD_NAME" in raised.value.fix
        # Nothing may be read, summarized, stored or recorded for an upload with nowhere to go.
        file.read.assert_not_awaited()
        summarize.assert_not_called()
        mock_cloudinary_upload.assert_not_called()
        mock_file_repo.create.assert_not_called()

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_success(
        self,
        mock_del_cache,
        mock_file_repo,
        mock_cloudinary_upload,
        mock_vector_index,
        mock_sandbox_mirror,
    ):
        mock_cloudinary_upload.return_value = {
            "secure_url": "https://res.cloudinary.com/test/uploaded.pdf"
        }
        mock_mirror, mock_sidecar = mock_sandbox_mirror

        with _summary("This is a summary"):
            result = await FileService.upload(
                file=_upload_file_mock(),
                user_id=USER_ID,
                conversation_id="conv-1",
            )

        assert result.url == "https://res.cloudinary.com/test/uploaded.pdf"
        assert result.filename == "report.pdf"
        assert result.description == "This is a summary"
        assert result.type == "application/pdf"
        assert result.sandbox_path == "/workspace/user-uploaded/report.pdf"
        assert result.file_id
        assert mock_cloudinary_upload.call_args.kwargs["resource_type"] == "raw"
        mock_mirror.assert_awaited_once()
        mock_file_repo.create.assert_awaited_once_with(result)
        _, replace = mock_vector_index
        indexed_user, indexed_file, chunks, _ = replace.await_args.args
        assert (indexed_user, indexed_file) == (USER_ID, result.file_id)
        assert [chunk.text for chunk in chunks] == ["This is a summary"]

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_the_projection_gets_the_bytes_and_summary(
        self,
        mock_del_cache,
        mock_file_repo,
        mock_cloudinary_upload,
        mock_vector_index,
    ):
        mock_cloudinary_upload.return_value = {"secure_url": "https://cdn.example/x.pdf"}

        page_summary = [{"data": {"page_number": 1, "content": "page-body"}}]

        with (
            _summary("This is a summary"),
            patch(
                "app.services.files.service.process_summary",
                return_value=("This is a summary", page_summary),
            ),
            patch(
                "app.services.files.service.mirror_upload",
                new_callable=AsyncMock,
                return_value="/workspace/x.pdf",
            ) as mirror,
        ):
            await FileService.upload(
                file=_upload_file_mock(),
                user_id=USER_ID,
                conversation_id="conv-1",
            )

        upload = last_await(mirror).kwargs["upload"]
        assert isinstance(upload, UploadMirror)
        assert len(upload.file_id) == 36
        assert upload.filename == "report.pdf"
        assert upload.content == _pdf_bytes()
        assert upload.content_type == "application/pdf"
        assert upload.description == "This is a summary"
        assert upload.page_wise_summary == page_summary

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    @patch("app.services.files.service.capture")
    async def test_captures_file_uploaded(
        self,
        mock_capture,
        mock_del_cache,
        mock_file_repo,
        mock_cloudinary_upload,
        mock_vector_index,
        mock_sandbox_mirror,
    ):
        mock_cloudinary_upload.return_value = {
            "secure_url": "https://res.cloudinary.com/test/uploaded.pdf"
        }

        with _summary("This is a summary"):
            await FileService.upload(
                file=_upload_file_mock(),
                user_id=USER_ID,
                conversation_id="conv-1",
            )

        mock_capture.assert_called_once_with(
            UserId(USER_ID),
            ChatFileUploaded(size_bytes=100, resource_type="raw", content_type="application/pdf"),
        )

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_the_wide_event_carries_the_callers_conversation_id(
        self,
        mock_del_cache,
        mock_file_repo,
        mock_cloudinary_upload,
        mock_vector_index,
        mock_sandbox_mirror,
    ):
        """upload() must hand _log_upload_context the real conversation id, or every upload's wide event silently degrades to ""."""
        mock_cloudinary_upload.return_value = {
            "secure_url": "https://res.cloudinary.com/test/uploaded.pdf"
        }

        with _summary("This is a summary"), patch("app.services.files.service.log") as log:
            await FileService.upload(
                file=_upload_file_mock(),
                user_id=USER_ID,
                conversation_id="conv-1",
            )

        contexts = [c.kwargs["file"] for c in log.set.call_args_list if "file" in c.kwargs]
        assert len(contexts) == 1
        assert contexts[0]["conversation_id"] == "conv-1"

    @pytest.mark.usefixtures("mock_file_repo", "mock_vector_index", "mock_sandbox_mirror")
    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_percent_encoded_filename_is_decoded(
        self, _mock_del_cache, mock_cloudinary_upload
    ):
        mock_cloudinary_upload.return_value = {
            "secure_url": "https://res.cloudinary.com/test/uploaded.pdf"
        }
        with _summary("Summary"):
            result = await FileService.upload(
                file=_upload_file_mock(filename="Q4%20plan%20(caf%C3%A9).pdf"), user_id=USER_ID
            )

        assert result.filename == "Q4 plan (café).pdf"

    async def test_missing_filename_raises_400(self):
        file = _upload_file_mock(filename=None)

        with pytest.raises(HTTPException) as exc_info:
            await FileService.upload(file=file, user_id=USER_ID)
        assert exc_info.value.status_code == 400
        assert "Filename is required" in exc_info.value.detail

    async def test_missing_filename_empty_string_raises_400(self):
        file = _upload_file_mock(filename="")

        with pytest.raises(HTTPException) as exc_info:
            await FileService.upload(file=file, user_id=USER_ID)
        assert exc_info.value.status_code == 400

    async def test_missing_content_type_raises_400(self):
        file = _upload_file_mock(content_type=None)

        with pytest.raises(HTTPException) as exc_info:
            await FileService.upload(file=file, user_id=USER_ID)
        assert exc_info.value.status_code == 400
        assert "Content type is required" in exc_info.value.detail

    async def test_empty_content_type_raises_400(self):
        file = _upload_file_mock(content_type="")

        with pytest.raises(HTTPException) as exc_info:
            await FileService.upload(file=file, user_id=USER_ID)
        assert exc_info.value.status_code == 400

    async def test_unsupported_content_type_raises_415(self):
        file = _upload_file_mock(content_type="application/x-msdownload")

        with pytest.raises(HTTPException) as exc_info:
            await FileService.upload(file=file, user_id=USER_ID)
        assert exc_info.value.status_code == 415

    async def test_file_too_large_raises_413(self):
        file = _upload_file_mock(filename="huge.pdf", content=_pdf_bytes(MAX_UPLOAD_BYTES + 1))

        with pytest.raises(HTTPException) as exc_info:
            await FileService.upload(file=file, user_id=USER_ID)
        assert exc_info.value.status_code == 413
        assert "10 MB" in exc_info.value.detail

    async def test_content_length_preflight_raises_413(self):
        """Oversize Content-Length is rejected before reading any bytes."""
        file = _upload_file_mock(filename="huge.pdf")

        with pytest.raises(HTTPException) as exc_info:
            await FileService.upload(
                file=file, user_id=USER_ID, content_length=MAX_UPLOAD_BYTES + 1
            )
        assert exc_info.value.status_code == 413
        file.read.assert_not_awaited()

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_file_exactly_10mb_succeeds(
        self,
        mock_del_cache,
        mock_file_repo,
        mock_cloudinary_upload,
        mock_vector_index,
    ):
        """File at exactly the size boundary should pass the size check."""
        mock_cloudinary_upload.return_value = {
            "secure_url": "https://res.cloudinary.com/test/uploaded.pdf"
        }
        file = _upload_file_mock(filename="big.pdf", content=_pdf_bytes(MAX_UPLOAD_BYTES))

        with _summary("summary"):
            result = await FileService.upload(file=file, user_id=USER_ID)
        assert result.file_id

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_cloudinary_missing_secure_url_raises_500(
        self,
        mock_del_cache,
        mock_cloudinary_upload,
    ):
        mock_cloudinary_upload.return_value = {}  # No secure_url

        with _summary("summary"):
            with pytest.raises(HTTPException) as exc_info:
                await FileService.upload(file=_upload_file_mock(), user_id=USER_ID)
            assert exc_info.value.status_code == 500
            assert "Invalid response" in exc_info.value.detail

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_cloudinary_exception_raises_500(
        self,
        mock_del_cache,
        mock_cloudinary_upload,
    ):
        mock_cloudinary_upload.side_effect = Exception("Cloudinary connection error")

        with _summary("summary"):
            with pytest.raises(HTTPException) as exc_info:
                await FileService.upload(file=_upload_file_mock(), user_id=USER_ID)
            assert exc_info.value.status_code == 500
            assert "Failed to upload file" in exc_info.value.detail

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_a_failed_row_write_discards_the_blob_nothing_references(
        self, mock_del_cache, mock_file_repo, mock_vector_index
    ):
        store = MagicMock(
            put=AsyncMock(return_value="https://cdn.example/uploaded.pdf"),
            delete=AsyncMock(),
        )
        mock_file_repo.create = AsyncMock(side_effect=Exception("db write failed"))

        with (
            patch("app.services.files.service.blob_store", return_value=store),
            _summary("summary"),
            pytest.raises(HTTPException),
        ):
            await FileService.upload(file=_upload_file_mock(), user_id=USER_ID)

        public_id = store.put.await_args.args[1]
        store.delete.assert_awaited_once_with(USER_ID, public_id)

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_a_failed_row_write_discards_the_workspace_copy_nothing_references(
        self, mock_del_cache, mock_file_repo, mock_vector_index, mock_sandbox_mirror
    ):
        store = MagicMock(
            put=AsyncMock(return_value="https://cdn.example/uploaded.pdf"),
            delete=AsyncMock(),
        )
        mock_file_repo.create = AsyncMock(side_effect=Exception("db write failed"))

        with (
            patch("app.services.files.service.blob_store", return_value=store),
            patch(
                "app.services.files.service.delete_upload", new_callable=AsyncMock
            ) as delete_workspace,
            _summary("summary"),
            pytest.raises(HTTPException),
        ):
            await FileService.upload(
                file=_upload_file_mock(), user_id=USER_ID, conversation_id="conv-1"
            )

        delete_workspace.assert_awaited_once_with(
            user_id=USER_ID, conversation_id="conv-1", name="report.pdf"
        )

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_a_failure_after_the_row_is_stored_keeps_the_blob_it_points_at(
        self, mock_del_cache, mock_file_repo, mock_vector_index
    ):
        store = MagicMock(
            put=AsyncMock(return_value="https://cdn.example/uploaded.pdf"),
            delete=AsyncMock(),
        )
        mock_file_repo.create = AsyncMock()

        with (
            patch("app.services.files.service.blob_store", return_value=store),
            patch(
                "app.services.files.service.index_file",
                AsyncMock(side_effect=Exception("vector store down")),
            ),
            _summary("summary"),
            pytest.raises(HTTPException),
        ):
            await FileService.upload(file=_upload_file_mock(), user_id=USER_ID)

        store.delete.assert_not_awaited()

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_db_insertion_fails_raises_500(
        self,
        mock_del_cache,
        mock_file_repo,
        mock_cloudinary_upload,
        mock_vector_index,
    ):
        mock_cloudinary_upload.return_value = {
            "secure_url": "https://res.cloudinary.com/test/uploaded.pdf"
        }
        mock_file_repo.create = AsyncMock(side_effect=Exception("db write failed"))

        with _summary("summary"):
            with pytest.raises(HTTPException) as exc_info:
                await FileService.upload(file=_upload_file_mock(), user_id=USER_ID)
            assert exc_info.value.status_code == 500
            assert "db write failed" in exc_info.value.detail

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_success_without_conversation_id_skips_mirror(
        self,
        mock_del_cache,
        mock_file_repo,
        mock_cloudinary_upload,
        mock_vector_index,
        mock_sandbox_mirror,
    ):
        mock_cloudinary_upload.return_value = {
            "secure_url": "https://res.cloudinary.com/test/uploaded.pdf"
        }
        mock_mirror, mock_sidecar = mock_sandbox_mirror

        with _summary("This is a summary"):
            result = await FileService.upload(
                file=_upload_file_mock(),
                user_id=USER_ID,
                conversation_id=None,
            )

        assert result.filename == "report.pdf"
        assert result.sandbox_path is None
        assert result.file_id
        mock_mirror.assert_not_awaited()
        mock_sidecar.assert_not_awaited()

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_success_with_list_summary(
        self,
        mock_del_cache,
        mock_file_repo,
        mock_cloudinary_upload,
        mock_vector_index,
        sample_document_summary_list,
    ):
        mock_cloudinary_upload.return_value = {
            "secure_url": "https://res.cloudinary.com/test/uploaded.pdf"
        }
        file = _upload_file_mock(filename="multipage.pdf")

        with _summary(sample_document_summary_list):
            result = await FileService.upload(file=file, user_id=USER_ID)

        assert result.description is not None
        assert "Summary of page 1" in result.description
        assert "Summary of page 2" in result.description


# ---------------------------------------------------------------------------
# process_summary
# ---------------------------------------------------------------------------


class TestProcessSummary:
    def test_string_input(self):
        description, page_wise = process_summary("Simple text summary")
        assert description == "Simple text summary"
        assert page_wise is None

    def test_list_input(self, sample_document_summary_list):
        description, page_wise = process_summary(sample_document_summary_list)
        assert "Summary of page 1" in description
        assert "Summary of page 2" in description
        assert description == "Summary of page 1. Summary of page 2. "
        assert isinstance(page_wise, list)
        assert len(page_wise) == 2
        assert page_wise[0]["summary"] == "Summary of page 1. "
        assert at(page_wise, 0, "data", "page_number") == 1

    def test_document_summary_model_input(self, sample_document_summary_model):
        description, page_wise = process_summary(sample_document_summary_model)
        assert description == "Summary of page 1"
        assert isinstance(page_wise, dict)
        assert page_wise["summary"] == "Summary of page 1"
        assert at(page_wise, "data", "page_number") == 1

    @pytest.mark.parametrize("as_list", [True, False], ids=["pages", "single"])
    def test_stored_pages_hold_only_json_values(self, as_list: bool) -> None:
        class _DatedSummary(DocumentSummaryModel):
            read_on: date

        dated = _DatedSummary(
            data=DocumentPageModel(page_number=1, content="c"),
            summary="s",
            read_on=date(2026, 1, 2),
        )

        _, page_wise = process_summary([dated] if as_list else dated)

        assert at(page_wise, *([0] if as_list else []), "read_on") == "2026-01-02"

    def test_invalid_type_raises_400(self):
        with pytest.raises(HTTPException) as exc_info:
            process_summary(12345)
        assert exc_info.value.status_code == 400
        assert "Invalid file description format" in exc_info.value.detail

    def test_none_input_raises_400(self):
        with pytest.raises(HTTPException) as exc_info:
            process_summary(None)
        assert exc_info.value.status_code == 400

    def test_dict_input_raises_400(self):
        with pytest.raises(HTTPException) as exc_info:
            process_summary({"summary": "test"})
        assert exc_info.value.status_code == 400

    def test_empty_string_input(self):
        description, page_wise = process_summary("")
        assert description == ""
        assert page_wise is None

    def test_empty_list_input(self):
        description, page_wise = process_summary([])
        assert description == ""
        assert isinstance(page_wise, list)
        assert len(page_wise) == 0


# ---------------------------------------------------------------------------
# index_file
# ---------------------------------------------------------------------------


class TestIndexFile:
    async def test_list_summary_indexes_one_chunk_per_page(
        self, mock_vector_index, sample_document_summary_list
    ):
        _, replace = mock_vector_index

        await index_file("f-1", USER_ID, sample_document_summary_list)

        user_id, file_id, chunks, embeddings = replace.await_args.args
        assert (user_id, file_id) == (USER_ID, "f-1")
        assert [(c.id, c.file_id, c.page_number, c.text) for c in chunks] == [
            ("f-1:1", "f-1", 1, "Summary of page 1. "),
            ("f-1:2", "f-1", 2, "Summary of page 2. "),
        ]
        assert len(embeddings) == 2

    async def test_string_summary_is_one_chunk_keyed_by_the_file_id(self, mock_vector_index):
        _, replace = mock_vector_index

        await index_file("f-1", USER_ID, "A plain text description")

        [chunk] = replace.await_args.args[2]
        assert (chunk.id, chunk.file_id, chunk.page_number, chunk.text) == (
            "f-1",
            "f-1",
            None,
            "A plain text description",
        )

    def test_no_summary_builds_no_chunks(self):
        assert build_chunks("f-1", None) == []

    async def test_document_summary_model_is_one_chunk(
        self, mock_vector_index, sample_document_summary_model
    ):
        _, replace = mock_vector_index

        await index_file("f-1", USER_ID, sample_document_summary_model)

        [chunk] = replace.await_args.args[2]
        assert chunk.text == "Summary of page 1"

    async def test_reindexing_replaces_instead_of_adding(self, mock_vector_index):
        """Regression: page vectors were stored under fresh ids and never deleted, so a reindex duplicated them."""
        _, replace = mock_vector_index

        await index_file("f-1", USER_ID, "first")
        await index_file("f-1", USER_ID, "second")

        assert [call.args[1] for call in replace.await_args_list] == ["f-1", "f-1"]

    async def test_an_embed_failure_is_logged_not_raised(self, mock_vector_index):
        embed, replace = mock_vector_index
        embed.side_effect = Exception("embed down")

        await index_file("f-1", USER_ID, "summary")

        replace.assert_not_awaited()

    async def test_a_write_failure_is_logged_not_raised(self, mock_vector_index):
        _, replace = mock_vector_index
        replace.side_effect = Exception("pg down")

        await index_file("f-1", USER_ID, "summary")


# ---------------------------------------------------------------------------
# FileService.delete
# ---------------------------------------------------------------------------


class TestFileServiceDelete:
    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_a_failed_blob_delete_leaves_the_row_so_the_retry_finds_the_file(
        self, mock_del_cache, mock_file_repo, mock_vector_index
    ):
        mock_file_repo.get_by_file_id = AsyncMock(return_value=_file_doc(public_id="pub-id"))
        mock_file_repo.delete_by_file_id = AsyncMock(return_value=True)
        store = MagicMock(delete=AsyncMock(side_effect=OSError("blob store is down")))

        with (
            patch("app.services.files.service.blob_store", return_value=store),
            pytest.raises(OSError, match="blob store is down"),
        ):
            await FileService.delete(file_id="f-1", user_id=USER_ID)

        mock_file_repo.delete_by_file_id.assert_not_awaited()

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_success(
        self,
        mock_del_cache,
        mock_file_repo,
        mock_cloudinary_destroy,
        mock_vector_index,
    ):
        mock_file_repo.get_by_file_id = AsyncMock(
            return_value=_file_doc(file_id="f-1", filename="doc.pdf", public_id="file_f-1_doc.pdf")
        )
        mock_file_repo.delete_by_file_id = AsyncMock(return_value=True)
        mock_cloudinary_destroy.return_value = {"result": "ok"}

        result = await FileService.delete(file_id="f-1", user_id=USER_ID)

        assert result.message == "File deleted successfully"
        assert result.file_id == "f-1"
        assert result.filename == "doc.pdf"
        mock_file_repo.delete_by_file_id.assert_awaited_once_with("f-1", USER_ID)
        mock_cloudinary_destroy.assert_called_once_with("file_f-1_doc.pdf")

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_delete_removes_the_workspace_copy(
        self,
        mock_del_cache,
        mock_file_repo,
        mock_cloudinary_destroy,
        mock_vector_index,
    ):
        mock_file_repo.get_by_file_id = AsyncMock(
            return_value=_file_doc(
                file_id="f-1",
                conversation_id="conv-1",
                sandbox_path="/workspace/sessions/conv-1/user-uploaded/f-1_doc.pdf",
            )
        )
        mock_file_repo.delete_by_file_id = AsyncMock(return_value=True)

        with patch(
            "app.services.files.service.delete_upload", new_callable=AsyncMock
        ) as delete_workspace:
            await FileService.delete(file_id="f-1", user_id=USER_ID)

        delete_workspace.assert_awaited_once_with(
            user_id=USER_ID,
            conversation_id="conv-1",
            name="f-1_doc.pdf",
        )

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_an_unscoped_file_skips_the_workspace_delete(
        self,
        mock_del_cache,
        mock_file_repo,
        mock_cloudinary_destroy,
        mock_vector_index,
    ):
        mock_file_repo.get_by_file_id = AsyncMock(
            return_value=_file_doc(
                file_id="f-1",
                conversation_id=None,
                sandbox_path="/workspace/sessions/old/user-uploaded/f-1_doc.pdf",
            )
        )
        mock_file_repo.delete_by_file_id = AsyncMock(return_value=True)

        with patch(
            "app.services.files.service.delete_upload", new_callable=AsyncMock
        ) as delete_workspace:
            await FileService.delete(file_id="f-1", user_id=USER_ID)

        delete_workspace.assert_not_awaited()

    async def test_user_id_none_raises_400(self):
        with pytest.raises(HTTPException) as exc_info:
            await FileService.delete(file_id="f-1", user_id=None)
        assert exc_info.value.status_code == 400
        assert "User ID is required" in exc_info.value.detail

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_file_not_found_raises_404(self, mock_del_cache, mock_file_repo):
        mock_file_repo.get_by_file_id = AsyncMock(return_value=None)

        with pytest.raises(HTTPException) as exc_info:
            await FileService.delete(file_id="f-nonexistent", user_id=USER_ID)
        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == "File not found"

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_delete_count_zero_raises_404(self, mock_del_cache, mock_file_repo):
        mock_file_repo.get_by_file_id = AsyncMock(return_value=_file_doc())
        mock_file_repo.delete_by_file_id = AsyncMock(return_value=False)

        with pytest.raises(HTTPException) as exc_info:
            await FileService.delete(file_id="f-1", user_id=USER_ID)
        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == "File not found"

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_cloudinary_fails_continues(
        self,
        mock_del_cache,
        mock_file_repo,
        mock_cloudinary_destroy,
        mock_vector_index,
    ):
        mock_file_repo.get_by_file_id = AsyncMock(return_value=_file_doc(public_id="pub-id"))
        mock_file_repo.delete_by_file_id = AsyncMock(return_value=True)
        mock_cloudinary_destroy.side_effect = Exception("Cloudinary error")

        # Should NOT raise
        result = await FileService.delete(file_id="f-1", user_id=USER_ID)
        assert result.message == "File deleted successfully"

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_cloudinary_non_ok_result_continues(
        self,
        mock_del_cache,
        mock_file_repo,
        mock_cloudinary_destroy,
        mock_vector_index,
    ):
        mock_file_repo.get_by_file_id = AsyncMock(return_value=_file_doc(public_id="pub-id"))
        mock_file_repo.delete_by_file_id = AsyncMock(return_value=True)
        mock_cloudinary_destroy.return_value = {"result": "not found"}

        result = await FileService.delete(file_id="f-1", user_id=USER_ID)
        assert result.message == "File deleted successfully"

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_vector_index_fails_continues(
        self,
        mock_del_cache,
        mock_file_repo,
        mock_cloudinary_destroy,
        mock_vector_index,
    ):
        mock_file_repo.get_by_file_id = AsyncMock(return_value=_file_doc(public_id="pub-id"))
        mock_file_repo.delete_by_file_id = AsyncMock(return_value=True)
        mock_cloudinary_destroy.return_value = {"result": "ok"}

        _, mock_vector_col = mock_vector_index
        mock_vector_col.adelete = AsyncMock(side_effect=Exception("vector index error"))

        result = await FileService.delete(file_id="f-1", user_id=USER_ID)
        assert result.message == "File deleted successfully"

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_no_public_id_skips_cloudinary(
        self,
        mock_del_cache,
        mock_file_repo,
        mock_cloudinary_destroy,
        mock_vector_index,
    ):
        mock_file_repo.get_by_file_id = AsyncMock(return_value=_file_doc(public_id=None))
        mock_file_repo.delete_by_file_id = AsyncMock(return_value=True)

        result = await FileService.delete(file_id="f-1", user_id=USER_ID)
        assert result.message == "File deleted successfully"
        mock_cloudinary_destroy.assert_not_called()

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_missing_public_id_key_skips_cloudinary(
        self,
        mock_del_cache,
        mock_file_repo,
        mock_cloudinary_destroy,
        mock_vector_index,
    ):
        mock_file_repo.get_by_file_id = AsyncMock(return_value=_file_doc(public_id=None))
        mock_file_repo.delete_by_file_id = AsyncMock(return_value=True)

        result = await FileService.delete(file_id="f-1", user_id=USER_ID)
        assert result.message == "File deleted successfully"
        mock_cloudinary_destroy.assert_not_called()


# ---------------------------------------------------------------------------
# FileService.update
# ---------------------------------------------------------------------------


class TestFileServiceUpdate:
    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_file_not_found_raises_404(self, mock_del_cache, mock_file_repo):
        mock_file_repo.get_by_file_id = AsyncMock(return_value=None)

        with pytest.raises(HTTPException) as exc_info:
            await FileService.update(
                file_id="f-missing",
                user_id=USER_ID,
                update_data=UpdateFileRequest(filename="new.pdf"),
            )
        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == "File not found"

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_success_with_metadata_only(self, mock_del_cache, mock_file_repo):
        mock_file_repo.get_by_file_id = AsyncMock(return_value=_file_doc(filename="old.pdf"))
        mock_file_repo.apply_metadata_update = AsyncMock(return_value=_file_doc(filename="new.pdf"))

        result = await FileService.update(
            file_id="f-1",
            user_id=USER_ID,
            update_data=UpdateFileRequest(filename="new.pdf"),
        )

        assert result.filename == "new.pdf"
        mock_file_repo.apply_metadata_update.assert_awaited_once()

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_renaming_updates_only_the_display_metadata(self, mock_del_cache, mock_file_repo):
        stored = _file_doc(
            file_id="f-1",
            filename="old.pdf",
            conversation_id="conv-1",
            sandbox_path="/workspace/sessions/conv-1/user-uploaded/f-1_old.pdf",
            page_wise_summary={"data": {"page_number": 1, "content": "page-body"}},
        )
        mock_file_repo.get_by_file_id = AsyncMock(return_value=stored)
        mock_file_repo.apply_metadata_update = AsyncMock(
            return_value=stored.model_copy(update={"filename": "new.pdf"})
        )

        with patch(
            "app.services.files.service.write_summary_sidecar", new_callable=AsyncMock
        ) as sidecar:
            await FileService.update(
                file_id="f-1",
                user_id=USER_ID,
                update_data=UpdateFileRequest(filename="new.pdf"),
            )

        update = last_await(mock_file_repo.apply_metadata_update).kwargs["update"]
        assert update.filename == "new.pdf"
        assert update.model_fields_set == {"filename"}
        sidecar_kwargs = last_await(sidecar).kwargs
        assert sidecar_kwargs["user_id"] == USER_ID
        assert sidecar_kwargs["conversation_id"] == "conv-1"
        assert sidecar_kwargs["safe_filename"] == "f-1_old.pdf"
        assert "# Summary: new.pdf" in sidecar_kwargs["summary_md"]
        assert "`application/pdf`" in sidecar_kwargs["summary_md"]
        assert "desc" in sidecar_kwargs["summary_md"]
        assert "page-body" in sidecar_kwargs["summary_md"]

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_a_page_only_summary_still_reaches_the_sidecar(
        self, mock_del_cache, mock_file_repo
    ):
        stored = _file_doc(
            file_id="f-1",
            filename="old.pdf",
            conversation_id="conv-1",
            description=None,
            sandbox_path="/workspace/sessions/conv-1/user-uploaded/f-1_old.pdf",
            page_wise_summary={"data": {"page_number": 1, "content": "page-body"}},
        )
        mock_file_repo.get_by_file_id = AsyncMock(return_value=stored)
        mock_file_repo.apply_metadata_update = AsyncMock(
            return_value=stored.model_copy(update={"filename": "new.pdf"})
        )

        with patch(
            "app.services.files.service.write_summary_sidecar", new_callable=AsyncMock
        ) as sidecar:
            await FileService.update(
                file_id="f-1",
                user_id=USER_ID,
                update_data=UpdateFileRequest(filename="new.pdf"),
            )

        assert "page-body" in last_await(sidecar).kwargs["summary_md"]

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_ignores_non_allowlisted_fields(self, mock_del_cache, mock_file_repo):
        """Only filename/description may be written; protected payload fields must never reach the update model (mass-assignment guard)."""
        mock_file_repo.get_by_file_id = AsyncMock(return_value=_file_doc(filename="old.pdf"))
        mock_file_repo.apply_metadata_update = AsyncMock(return_value=_file_doc())

        await FileService.update(
            file_id="f-1",
            user_id=USER_ID,
            update_data=UpdateFileRequest.model_validate(
                {
                    "filename": "new.pdf",
                    # Everything below is attacker-supplied and must be dropped.
                    "user_id": "someone-else",
                    "file_id": "f-hijack",
                    "created_at": datetime(2000, 1, 1, tzinfo=UTC),
                    "is_admin": True,
                    "type": "text/html",
                }
            ),
        )

        call = last_await(mock_file_repo.apply_metadata_update)
        # The write is scoped to the caller's own user_id and keyed by file_id.
        assert call.args[0] == "f-1"
        assert call.kwargs["user_id"] == USER_ID
        # Only the allowlisted field survives into the typed update.
        set_fields = call.kwargs["update"].model_dump(exclude_unset=True)
        assert set_fields == {"filename": "new.pdf"}

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_file_not_found_after_update_raises_404(self, mock_del_cache, mock_file_repo):
        mock_file_repo.get_by_file_id = AsyncMock(return_value=_file_doc())
        # The file vanished between the read and the write.
        mock_file_repo.apply_metadata_update = AsyncMock(return_value=None)

        with pytest.raises(HTTPException) as exc_info:
            await FileService.update(
                file_id="f-1",
                user_id=USER_ID,
                update_data=UpdateFileRequest(filename="new.pdf"),
            )
        assert exc_info.value.status_code == 404
        assert "not found after update" in exc_info.value.detail

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_no_conversation_id_uses_existing(self, mock_del_cache, mock_file_repo):
        mock_file_repo.get_by_file_id = AsyncMock(
            return_value=_file_doc(conversation_id="conv-existing", description="desc")
        )
        mock_file_repo.apply_metadata_update = AsyncMock(
            return_value=_file_doc(description="updated desc")
        )

        with patch(
            "app.services.files.service.index_file",
            new_callable=AsyncMock,
        ) as mock_reindex:
            await FileService.update(
                file_id="f-1",
                user_id=USER_ID,
                update_data=UpdateFileRequest(description="updated desc"),
                conversation_id=None,
            )

        mock_reindex.assert_awaited_once_with(
            file_id="f-1", user_id=USER_ID, summary="updated desc"
        )

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_empty_update_still_returns(self, mock_del_cache, mock_file_repo):
        # An update with no writable fields still bumps updated_at and returns.
        mock_file_repo.get_by_file_id = AsyncMock(return_value=_file_doc())
        mock_file_repo.apply_metadata_update = AsyncMock(return_value=_file_doc())

        result = await FileService.update(
            file_id="f-1",
            user_id=USER_ID,
            update_data=UpdateFileRequest(filename="doc.pdf"),  # same name
        )
        assert result is not None

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_description_not_updated_skips_reindex(self, mock_del_cache, mock_file_repo):
        """When description is not in update_data, the vector index is untouched."""
        mock_file_repo.get_by_file_id = AsyncMock(return_value=_file_doc(description=None))
        mock_file_repo.apply_metadata_update = AsyncMock(
            return_value=_file_doc(filename="renamed.pdf", description=None)
        )

        with patch(
            "app.services.files.service.index_file",
            new_callable=AsyncMock,
        ) as mock_reindex:
            await FileService.update(
                file_id="f-1",
                user_id=USER_ID,
                update_data=UpdateFileRequest(filename="renamed.pdf"),
            )

        mock_reindex.assert_not_awaited()


# ---------------------------------------------------------------------------
# Exact pins for the upload flow's logging and identity behavior
# ---------------------------------------------------------------------------


class TestLogUploadContext:
    def _ctx(self, *, has_summary: bool = False, page_count: int = 0) -> FileContext:
        return {
            "operation": "upload",
            "file_id": "f1",
            "content_type": "application/pdf",
            "size_bytes": 1,  # len(b"x") -- both tests below upload single-byte content
            "conversation_id": "",
            "has_summary": has_summary,
            "page_count": page_count,
        }

    def test_context_fields_are_exact(self) -> None:
        summary = _UploadSummary(
            description="desc",
            page_wise_summary=[{"page": 1, "summary": "p1"}, {"page": 2, "summary": "p2"}],
        )
        with patch("app.services.files.service.log") as log:
            _log_upload_context(
                _PreparedUpload(
                    file_id="f1",
                    filename="report.pdf",
                    content=b"x",
                    content_type="application/pdf",
                    resource_type="raw",
                ),
                conversation_id=None,
                summary=summary,
            )

        ctx = log.set.call_args.kwargs["file"]
        assert ctx == self._ctx(has_summary=True, page_count=2)

    def test_conversation_id_falls_back_to_empty_string(self) -> None:
        summary = _UploadSummary(description=None, page_wise_summary=[])
        with patch("app.services.files.service.log") as log:
            _log_upload_context(
                _PreparedUpload(
                    file_id="f2",
                    filename="a.txt",
                    content=b"x",
                    content_type="text/plain",
                    resource_type="raw",
                ),
                conversation_id=None,
                summary=summary,
            )

        ctx = log.set.call_args.kwargs["file"]
        assert ctx["conversation_id"] == ""
        assert ctx["has_summary"] is False
        assert ctx["page_count"] == 0


class TestFileServiceUploadPins:
    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_file_id_is_a_uuid_string_and_metadata_is_persisted_verbatim(
        self,
        mock_del_cache,
        mock_file_repo,
        mock_cloudinary_upload,
        mock_vector_index,
        mock_sandbox_mirror,
    ):
        mock_cloudinary_upload.return_value = {
            "secure_url": "https://res.cloudinary.com/test/uploaded.pdf"
        }

        with _summary("Summary text"):
            result = await FileService.upload(
                file=_upload_file_mock(),
                user_id=USER_ID,
                conversation_id="conv-1",
            )

        # file_id must be a real UUID string — a mutated generator would break
        # every downstream lookup.
        parsed = UUID(result.file_id)
        assert str(parsed) == result.file_id

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_summary_is_processed_into_description_and_pages(
        self,
        mock_del_cache,
        mock_file_repo,
        mock_cloudinary_upload,
        mock_vector_index,
        mock_sandbox_mirror,
    ):
        mock_cloudinary_upload.return_value = {
            "secure_url": "https://res.cloudinary.com/test/uploaded.pdf"
        }
        # A real PageWiseSummary is a list of DocumentSummaryModel dumps
        # (``{"data": {...}, "summary": ...}``) -- render_summary_markdown
        # (exercised for real via mock_sandbox_mirror) indexes into that shape.
        page_summary = [{"summary": "page-one", "data": {"page_number": 1, "content": "body"}}]
        with patch(
            "app.services.files.service.generate_file_summary", new_callable=AsyncMock
        ) as gen:
            gen.return_value = {"pages": [{"page_number": 1, "summary": "s"}]}
            with patch(
                "app.services.files.service.process_summary",
                return_value=("short desc", page_summary),
            ) as proc:
                result = await FileService.upload(
                    file=_upload_file_mock(),
                    user_id=USER_ID,
                    conversation_id="conv-1",
                )

        proc.assert_called_once_with({"pages": [{"page_number": 1, "summary": "s"}]})
        assert result.description == "short desc"
        assert result.page_wise_summary == page_summary


# ---------------------------------------------------------------------------
# Self-host: uploads land on the local volume, no Cloudinary account involved
# ---------------------------------------------------------------------------


@pytest.fixture
def selfhost_volume(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setattr(settings, "ENV", "selfhost")
    monkeypatch.setattr(settings, "LOCAL_FILE_STORAGE_PATH", str(tmp_path))
    monkeypatch.setattr("app.services.blob_store._is_mountpoint", lambda _p: True)
    with (
        patch("app.services.cloudinary_config.providers.get", return_value=None),
        patch("app.services.blob_store.cloudinary.uploader") as cloudinary_sdk,
    ):
        yield tmp_path
    cloudinary_sdk.upload.assert_not_called()
    cloudinary_sdk.destroy.assert_not_called()


class TestFileServiceOnSelfHost:
    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_an_upload_is_stored_on_the_volume_and_served_by_the_blob_route(
        self,
        mock_del_cache,
        mock_file_repo,
        mock_vector_index,
        mock_sandbox_mirror,
        selfhost_volume,
    ):
        content = _pdf_bytes()
        with _summary("summary"):
            result = await FileService.upload(
                file=_upload_file_mock(content=content), user_id=USER_ID, conversation_id="c-1"
            )

        assert result.url == f"/api/v1/blobs/{USER_ID}/{result.public_id}"
        assert (selfhost_volume / USER_ID / result.public_id / "data").read_bytes() == content
        meta = (selfhost_volume / USER_ID / result.public_id / "meta.json").read_text()
        assert LocalBlobMeta.model_validate_json(meta).kind is BlobKind.CHAT_UPLOAD
        mock_file_repo.create.assert_awaited_once()

    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_deleting_a_file_removes_its_blob(
        self, mock_del_cache, mock_file_repo, mock_vector_index, selfhost_volume
    ):
        blob = selfhost_volume / USER_ID / "file_f-1_doc.pdf"
        blob.mkdir(parents=True)
        (blob / "data").write_bytes(b"x")
        mock_file_repo.get_by_file_id = AsyncMock(
            return_value=_file_doc(public_id="file_f-1_doc.pdf")
        )
        mock_file_repo.delete_by_file_id = AsyncMock(return_value=True)

        await FileService.delete(file_id="f-1", user_id=USER_ID)

        assert not blob.exists()

    async def test_attaching_reads_the_stored_bytes_from_the_volume(
        self, mock_file_repo, mock_sandbox_mirror, selfhost_volume
    ):
        blob = selfhost_volume / USER_ID / "pub-id"
        blob.mkdir(parents=True)
        (blob / "data").write_bytes(b"stored bytes")
        (blob / "meta.json").write_text(
            LocalBlobMeta(
                content_type="application/pdf", kind=BlobKind.CHAT_UPLOAD
            ).model_dump_json()
        )
        mock_file_repo.get_by_file_id = AsyncMock(return_value=_file_doc())
        mock_mirror, _ = mock_sandbox_mirror

        await FileService.attach_uploads(["f-1"], USER_ID, "conv-1")

        assert mock_mirror.await_args.kwargs["upload"].content == b"stored bytes"


# FileService.attach_uploads
# ---------------------------------------------------------------------------


def _attach_blob_store(content: bytes = b"image-bytes") -> MagicMock:
    """Build a blob store whose read returns content."""
    store = MagicMock()
    store.read = AsyncMock(return_value=content)
    return store


class TestFileServiceAttachUploads:
    """The guarantee behind every chat turn: files are scoped and on disk."""

    async def test_mirrors_and_stamps_the_conversation(self, mock_file_repo):
        document = _file_doc(
            file_id="f-1",
            filename="table.png",
            type="image/png",
            url="https://cdn.example/table.png",
            conversation_id=None,
            sandbox_path=None,
        )
        mock_file_repo.get_by_file_id.return_value = document
        store = _attach_blob_store()
        mirrored = "/workspace/sessions/conv-1/user-uploaded/f-1_table.png"

        with (
            patch("app.services.files.service.blob_store", return_value=store),
            patch(
                "app.services.files.service.mirror_upload",
                new_callable=AsyncMock,
                return_value=mirrored,
            ) as mirror,
            patch("app.services.files.service.session_root") as session_root,
        ):
            session_root.return_value.exists.return_value = False
            await FileService.attach_uploads(["f-1"], USER_ID, "conv-1")

        mock_file_repo.get_by_file_id.assert_awaited_once_with("f-1", USER_ID)
        # The blob is located from Postgres, never from a request payload.
        store.read.assert_awaited_once_with(USER_ID, "pub-id", "https://cdn.example/table.png")
        upload = last_await(mirror).kwargs["upload"]
        assert isinstance(upload, UploadMirror)
        mirror.assert_awaited_once_with(
            user_id=USER_ID,
            conversation_id="conv-1",
            upload=upload,
        )
        assert upload.file_id == "f-1"
        assert upload.filename == "table.png"
        assert upload.content == b"image-bytes"
        assert upload.content_type == "image/png"
        assert upload.description == "desc"

        # Scoped in the caller's transaction, then the mirror's path once it committed.
        assert mock_file_repo.apply_metadata_update.await_args_list == [
            call("f-1", user_id=USER_ID, update=FileUpdate(conversation_id="conv-1")),
            call(
                "f-1",
                user_id=USER_ID,
                update=FileUpdate(conversation_id="conv-1", sandbox_path=mirrored),
            ),
        ]

    async def test_is_idempotent_when_scoped_and_on_disk(self, mock_file_repo):
        document = _file_doc(
            file_id="f-1",
            filename="table.png",
            conversation_id="conv-1",
            sandbox_path="/workspace/sessions/conv-1/user-uploaded/f-1_table.png",
        )
        mock_file_repo.get_by_file_id.return_value = document

        store = _attach_blob_store()
        with (
            patch("app.services.files.service.blob_store", return_value=store),
            patch("app.services.files.service.mirror_upload", new_callable=AsyncMock) as mirror,
            patch("app.services.files.service.session_root") as session_root,
        ):
            session_root.return_value.exists.return_value = True
            await FileService.attach_uploads(["f-1"], USER_ID, "conv-1")

        store.read.assert_not_awaited()
        mirror.assert_not_called()
        mock_file_repo.apply_metadata_update.assert_not_awaited()
        session_root.assert_called_once_with(USER_ID, "conv-1")
        session_root.return_value.__truediv__.assert_called_once_with("user-uploaded/f-1_table.png")

    async def test_re_mirrors_when_the_document_lost_its_path(self, mock_file_repo):
        """A scoped row without sandbox_path must not be trusted just because the file is on disk."""
        document = _file_doc(
            file_id="f-1",
            filename="table.png",
            conversation_id="conv-1",
            sandbox_path=None,
        )
        mock_file_repo.get_by_file_id.return_value = document
        store = _attach_blob_store()

        with (
            patch("app.services.files.service.blob_store", return_value=store),
            patch(
                "app.services.files.service.mirror_upload",
                new_callable=AsyncMock,
                return_value="/workspace/sessions/conv-1/user-uploaded/f-1_table.png",
            ) as mirror,
            patch("app.services.files.service.write_summary_sidecar", new_callable=AsyncMock),
            patch("app.services.files.service.session_root") as session_root,
        ):
            session_root.return_value.exists.return_value = True
            await FileService.attach_uploads(["f-1"], USER_ID, "conv-1")

        mirror.assert_awaited_once()

    async def test_stamps_the_conversation_when_the_download_fails(self, mock_file_repo):
        document = _file_doc(
            file_id="f-1",
            filename="table.png",
            conversation_id=None,
            sandbox_path=None,
        )
        mock_file_repo.get_by_file_id.return_value = document
        store = _attach_blob_store()
        store.read.side_effect = RuntimeError("cdn down")

        with (
            patch("app.services.files.service.blob_store", return_value=store),
            patch("app.services.files.service.mirror_upload", new_callable=AsyncMock) as mirror,
            patch("app.services.files.service.session_root") as session_root,
            patch("app.services.files.service.log") as mock_log,
        ):
            session_root.return_value.exists.return_value = False
            await FileService.attach_uploads(["f-1"], USER_ID, "conv-1")

        mirror.assert_not_awaited()
        # Nothing retries the mirror but a resend of the file, so the failure is an error.
        assert mock_log.error.call_args.args[0] == "[files] attach: download failed"
        assert mock_log.error.call_args.kwargs == {
            "file_id": "f-1",
            "filename": "table.png",
            "error": "cdn down",
            "error_type": "RuntimeError",
            "user_id": USER_ID,
            "conversation_id": "conv-1",
        }
        update = mock_file_repo.apply_metadata_update.await_args.kwargs["update"]
        assert update.conversation_id == "conv-1"
        # A stale path left over from an earlier mirror must not be advertised.
        assert update.sandbox_path is None

    async def test_a_document_without_a_stored_blob_is_a_download_failure(self, mock_file_repo):
        mock_file_repo.get_by_file_id.return_value = _file_doc(public_id=None, conversation_id=None)
        store = _attach_blob_store()

        with (
            patch("app.services.files.service.blob_store", return_value=store),
            patch("app.services.files.service.mirror_upload", new_callable=AsyncMock) as mirror,
            patch("app.services.files.service.log") as mock_log,
        ):
            await FileService.attach_uploads(["f-1"], USER_ID, "conv-1")

        store.read.assert_not_awaited()
        mirror.assert_not_awaited()
        assert mock_log.error.call_args.args[0] == "[files] attach: download failed"
        assert mock_log.error.call_args.kwargs["error"] == "file f-1 has no stored blob"
        update = mock_file_repo.apply_metadata_update.await_args.kwargs["update"]
        assert update.conversation_id == "conv-1"

    async def test_ignores_a_file_the_user_does_not_own(self, mock_file_repo):
        mock_file_repo.get_by_file_id.return_value = None
        store = _attach_blob_store()

        with (
            patch("app.services.files.service.blob_store", return_value=store),
            patch("app.services.files.service.mirror_upload", new_callable=AsyncMock) as mirror,
            patch("app.services.files.service.log") as mock_log,
        ):
            await FileService.attach_uploads(["someone-elses"], USER_ID, "conv-1")

        store.read.assert_not_awaited()
        mirror.assert_not_called()
        mock_file_repo.apply_metadata_update.assert_not_awaited()
        assert mock_log.warning.call_args.args[0] == "[files] attach: file not found for user"
        assert mock_log.warning.call_args.kwargs == {
            "file_id": "someone-elses",
            "user_id": USER_ID,
            "conversation_id": "conv-1",
        }

    async def test_refuses_a_file_scoped_to_another_conversation(self, mock_file_repo):
        document = _file_doc(
            file_id="f-1",
            filename="table.png",
            conversation_id="conv-other",
            sandbox_path="/workspace/sessions/conv-other/user-uploaded/f-1_table.png",
        )
        mock_file_repo.get_by_file_id.return_value = document
        store = _attach_blob_store()

        with (
            patch("app.services.files.service.blob_store", return_value=store),
            patch("app.services.files.service.mirror_upload", new_callable=AsyncMock) as mirror,
            patch("app.services.files.service.log") as mock_log,
        ):
            await FileService.attach_uploads(["f-1"], USER_ID, "conv-1")

        store.read.assert_not_awaited()
        mirror.assert_not_called()
        mock_file_repo.apply_metadata_update.assert_not_awaited()
        assert mock_log.warning.call_args.args[0] == (
            "[files] attach: file belongs to another conversation"
        )
        assert mock_log.warning.call_args.kwargs == {
            "file_id": "f-1",
            "file_conversation_id": "conv-other",
            "conversation_id": "conv-1",
            "user_id": USER_ID,
        }

    async def test_skips_an_unsafe_filename_without_a_download(self, mock_file_repo):
        document = _file_doc(file_id="f-1", filename="...")
        mock_file_repo.get_by_file_id.return_value = document
        store = _attach_blob_store()

        with (
            patch("app.services.files.service.blob_store", return_value=store),
            patch("app.services.files.service.mirror_upload", new_callable=AsyncMock) as mirror,
            patch("app.services.files.service.log") as mock_log,
        ):
            await FileService.attach_uploads(["f-1"], USER_ID, "conv-1")

        store.read.assert_not_awaited()
        mirror.assert_not_called()
        mock_file_repo.apply_metadata_update.assert_not_awaited()
        assert mock_log.warning.call_args.args[0] == (
            "[files] attach: skipping file, unsafe filename"
        )
        kwargs = mock_log.warning.call_args.kwargs
        assert kwargs["file_id"] == "f-1"
        assert kwargs["filename"] == "..."
        assert kwargs["error"] == "filename is empty after sanitization"
        assert kwargs["user_id"] == USER_ID
        assert kwargs["conversation_id"] == "conv-1"

    async def test_downloads_each_file_once_for_duplicate_ids(self, mock_file_repo):
        document = _file_doc(file_id="f-1", filename="table.png")
        mock_file_repo.get_by_file_id.return_value = document
        store = _attach_blob_store()

        with (
            patch("app.services.files.service.blob_store", return_value=store),
            patch(
                "app.services.files.service.mirror_upload",
                new_callable=AsyncMock,
                return_value="/workspace/sessions/conv-1/user-uploaded/f-1_table.png",
            ),
            patch("app.services.files.service.write_summary_sidecar", new_callable=AsyncMock),
            patch("app.services.files.service.session_root") as session_root,
        ):
            session_root.return_value.exists.return_value = False
            await FileService.attach_uploads(["f-1", "f-1"], USER_ID, "conv-1")

        assert store.read.await_count == 1
        assert mock_file_repo.get_by_file_id.await_count == 1
        # One scoping write, one for the mirror's path.
        assert mock_file_repo.apply_metadata_update.await_count == 2

    async def test_no_ids_is_a_no_op(self, mock_file_repo):
        with patch("app.services.files.service.blob_store") as store:
            await FileService.attach_uploads([], USER_ID, "conv-1")

        store.assert_not_called()
        mock_file_repo.get_by_file_id.assert_not_awaited()


class TestFileServiceGetUploads:
    async def test_keeps_this_conversations_and_unattached_files_and_omits_another_conversations(
        self, mock_file_repo
    ):
        mock_file_repo.find_by_ids_for_user.return_value = [
            _file_doc(
                file_id="mine",
                conversation_id="conv-1",
                type="image/png",
                description="a table",
                sandbox_path="/workspace/sessions/conv-1/user-uploaded/mine.png",
            ),
            _file_doc(file_id="legacy", conversation_id=None),
            _file_doc(file_id="foreign", conversation_id="conv-2"),
        ]

        uploads = await FileService.get_uploads(["mine", "legacy", "foreign"], USER_ID, "conv-1")

        mock_file_repo.find_by_ids_for_user.assert_awaited_once_with(
            ["mine", "legacy", "foreign"], USER_ID
        )
        # An upload not yet attached is this turn's: its send attaches it with the message.
        assert [upload.fileId for upload in uploads] == ["mine", "legacy"]
        assert uploads[0].type == "image/png"
        assert uploads[0].description == "a table"
        assert uploads[0].sandbox_path == "/workspace/sessions/conv-1/user-uploaded/mine.png"


class TestUploadFailureLogging:
    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_an_unexpected_failure_reports_its_cause(self, mock_del_cache):
        with (
            patch("app.services.files.service.capture"),
            patch(
                "app.services.files.service.blob_store",
                return_value=MagicMock(put=AsyncMock(), delete=AsyncMock()),
            ),
            patch(
                "app.services.files.service.generate_file_summary",
                new_callable=AsyncMock,
                side_effect=RuntimeError("boom"),
            ),
            patch("app.services.files.service.log") as mock_log,
        ):
            with pytest.raises(HTTPException) as raised:
                await FileService.upload(
                    file=_upload_file_mock(),
                    user_id=USER_ID,
                    conversation_id="conv-1",
                )

        assert raised.value.status_code == 500
        kwargs = mock_log.error.call_args.kwargs
        assert kwargs["error"] == "boom"
        assert kwargs["error_type"] == "RuntimeError"
        assert kwargs["user_id"] == USER_ID
        assert kwargs["conversation_id"] == "conv-1"
        assert kwargs["exc_info"] is True


class TestAttachMirror:
    async def test_the_mirror_gets_the_document_fields(self, mock_file_repo):
        document = _file_doc(
            file_id="f-1",
            filename="table.png",
            type="image/png",
            description="a table",
            page_wise_summary={"data": {"page_number": 1, "content": "body"}},
        )
        mock_file_repo.get_by_file_id.return_value = document
        store = _attach_blob_store()

        with (
            patch("app.services.files.service.blob_store", return_value=store),
            patch(
                "app.services.files.service.mirror_upload",
                new_callable=AsyncMock,
                return_value="/w/x",
            ) as mirror,
        ):
            await FileService.attach_uploads(["f-1"], USER_ID, "conv-1")

        upload = last_await(mirror).kwargs["upload"]
        assert isinstance(upload, UploadMirror)
        mirror.assert_awaited_once_with(
            user_id=USER_ID,
            conversation_id="conv-1",
            upload=upload,
        )
        assert upload.file_id == "f-1"
        assert upload.filename == "table.png"
        assert upload.content == b"image-bytes"
        assert upload.content_type == "image/png"
        assert upload.description == "a table"
        assert upload.page_wise_summary == {"data": {"page_number": 1, "content": "body"}}


class TestUpdateWithoutConversation:
    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_no_sidecar_rewrite_without_a_conversation(self, mock_del_cache, mock_file_repo):
        stored = _file_doc(
            file_id="f-1",
            filename="old.pdf",
            conversation_id=None,
            sandbox_path="/workspace/sessions/conv-1/user-uploaded/f-1_old.pdf",
        )
        mock_file_repo.get_by_file_id = AsyncMock(return_value=stored)
        mock_file_repo.apply_metadata_update = AsyncMock(
            return_value=stored.model_copy(update={"description": "new"})
        )

        with patch(
            "app.services.files.service.write_summary_sidecar", new_callable=AsyncMock
        ) as sidecar:
            await FileService.update(
                file_id="f-1",
                user_id=USER_ID,
                update_data=UpdateFileRequest(description="new"),
            )

        sidecar.assert_not_awaited()


class TestUpdateWithoutMetadataChanges:
    @patch(PATCH_DELETE_CACHE, new_callable=AsyncMock)
    async def test_no_sidecar_when_neither_name_nor_description_changes(
        self, mock_del_cache, mock_file_repo
    ):
        stored = _file_doc(
            file_id="f-1",
            filename="old.pdf",
            conversation_id="conv-1",
            sandbox_path="/workspace/sessions/conv-1/user-uploaded/f-1_old.pdf",
        )
        mock_file_repo.get_by_file_id = AsyncMock(return_value=stored)
        mock_file_repo.apply_metadata_update = AsyncMock(return_value=stored)

        with patch(
            "app.services.files.service.write_summary_sidecar", new_callable=AsyncMock
        ) as sidecar:
            await FileService.update(
                file_id="f-1",
                user_id=USER_ID,
                update_data=UpdateFileRequest(),
            )

        sidecar.assert_not_awaited()


class TestStoredSummary:
    def test_a_per_page_list_is_rebuilt_into_page_models_in_order(self) -> None:
        pages = [
            {"data": {"page_number": 1, "content": "one"}, "summary": "first"},
            {"data": {"page_number": 2, "content": "two"}, "summary": "second"},
        ]

        summary = stored_summary(_file_doc(page_wise_summary=pages))

        assert summary == [DocumentSummaryModel.model_validate(page) for page in pages]

    def test_a_single_summary_dict_is_rebuilt_into_one_page_model(self) -> None:
        page = {"data": {"page_number": 1, "content": "only"}, "summary": "the one"}

        summary = stored_summary(_file_doc(page_wise_summary=page))

        assert summary == DocumentSummaryModel.model_validate(page)

    def test_a_file_without_page_summaries_falls_back_to_its_description(self) -> None:
        assert stored_summary(_file_doc(page_wise_summary=None, description="plain")) == "plain"


class TestRenderSummaryMarkdown:
    def test_a_page_wise_summary_renders_each_page_in_order(self) -> None:
        pages: PageWiseSummary = [
            {"summary": " first gist ", "data": {"page_number": 1, "content": " first body "}},
            {"summary": "second gist", "data": {"page_number": 2, "content": "second body"}},
        ]

        markdown = render_summary_markdown("a.pdf", "application/pdf", "About a", pages)

        assert markdown == (
            "# Summary: a.pdf\n\n- Type: `application/pdf`\n\n"
            "## Overview\n\nAbout a\n\n"
            "## Page 1\n\n**Summary:** first gist\n\nfirst body\n\n"
            "## Page 2\n\n**Summary:** second gist\n\nsecond body\n"
        )

    def test_a_page_without_summary_or_content_keeps_only_its_heading(self) -> None:
        markdown = render_summary_markdown("a.pdf", "application/pdf", None, [{"data": {}}])

        assert markdown == "# Summary: a.pdf\n\n- Type: `application/pdf`\n\n## Page ?\n"

    def test_a_single_page_summary_renders_its_content_section(self) -> None:
        markdown = render_summary_markdown(
            "a.txt", "text/plain", None, {"data": {"content": " the text "}}
        )

        assert markdown.endswith("## Content\n\nthe text\n")
