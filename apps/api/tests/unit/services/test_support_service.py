"""Unit tests for the support service (app/services/support_service.py)."""

from datetime import UTC, datetime, timedelta, tzinfo
import re
from typing import Self, cast
from unittest.mock import AsyncMock, MagicMock, call, patch
import uuid

from fastapi import HTTPException, UploadFile
import pytest
import time_machine

from app.constants.files import BlobKind
from app.db.repositories.errors import RepositoryError
from app.models.outbox_models import Owed, SupportEmails
from app.models.support_models import (
    SupportAttachment,
    SupportRequestCreate,
    SupportRequestDocument,
    SupportRequestResponse,
    SupportRequestStatus,
    SupportRequestType,
)
from app.models.user_models import UserDocument
from app.services.support_service import (
    MAX_ATTACHMENTS,
    SUPPORT_EMAILS,
    SupportLimitReachedError,
    _delete_uploaded_files,
    _process_attachments,
    _upload_single_attachment,
    create_support_request,
    create_support_request_with_attachments,
    get_user_support_requests,
    submit_from_chat,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.support import SupportFormSubmitted
from tests.helpers import last_await

# ---------------------------------------------------------------------------
# Shared constants
# ---------------------------------------------------------------------------

# An ObjectId-format id: a successful submission captures on it.
_SERVICE = "app.services.support_service"
USER_ID = "6ac74a19fa5dfaf1f5770471"
USER_EMAIL = "testuser@example.com"
USER_NAME = "Test User"
TICKET_ID = "GAIA-20260320-ABCD1234"
REQUEST_ID = "req-uuid-1234"

ALLOWED_TYPES = ["image/jpeg", "image/jpg", "image/png", "image/webp"]
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10MB


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_support_repo():
    """Patch the support-requests repository seam.

    create echoes the document back with updated_at stamped (as the real
    base does on insert); delete reports a successful rollback by default.
    """
    repo = AsyncMock()

    async def _create(doc: SupportRequestDocument) -> SupportRequestDocument:
        if doc.updated_at is None:
            doc.updated_at = datetime.now(UTC)
        return doc

    repo.create.side_effect = _create
    repo.delete.return_value = True
    with patch("app.services.support_service.support_request_repository", repo):
        yield repo


@pytest.fixture
def mock_blob_store():
    store = MagicMock()
    store.put = AsyncMock(return_value="https://res.cloudinary.com/demo/support/ticket_file.png")
    store.delete = AsyncMock()
    with patch("app.services.support_service.blob_store", return_value=store):
        yield store


@pytest.fixture
def sample_request_data():
    return SupportRequestCreate(
        type=SupportRequestType.SUPPORT,
        title="Test Support Request",
        description="This is a test support request with enough characters.",
    )


@pytest.fixture
def sample_feature_request_data():
    return SupportRequestCreate(
        type=SupportRequestType.FEATURE,
        title="Feature Request",
        description="I would like a feature that does something useful.",
    )


def _make_upload_file(
    filename: str = "test.png",
    content_type: str = "image/png",
    content: bytes = b"fake-image-data",
) -> UploadFile:
    """Create a mock UploadFile with controllable attributes."""
    upload = MagicMock(spec=UploadFile)
    upload.filename = filename
    upload.content_type = content_type
    upload.read = AsyncMock(return_value=content)
    return upload


def _make_support_doc(
    request_id: str = REQUEST_ID,
    ticket_id: str = TICKET_ID,
    req_type: SupportRequestType = SupportRequestType.SUPPORT,
) -> SupportRequestDocument:
    """Build a support request document as the repository returns it."""
    now = datetime.now(UTC)
    return SupportRequestDocument(
        id=request_id,
        ticket_id=ticket_id,
        user_id=USER_ID,
        user_email=USER_EMAIL,
        user_name=USER_NAME,
        type=req_type,
        title="Test Request",
        description="A test support request with enough characters.",
        created_at=now,
        updated_at=now,
    )


# ===========================================================================
# _delete_uploaded_files
# ===========================================================================


class TestDeleteUploadedFiles:
    async def test_each_attachment_is_deleted_under_its_owner(self, mock_blob_store):
        await _delete_uploaded_files("user-1", ["support/T_a.png", "support/T_b.png"])

        assert mock_blob_store.delete.await_args_list == [
            call("user-1", "support/T_a.png"),
            call("user-1", "support/T_b.png"),
        ]

    async def test_empty_list_deletes_nothing(self, mock_blob_store):
        await _delete_uploaded_files("user-1", [])
        mock_blob_store.delete.assert_not_awaited()


# ===========================================================================
# _upload_single_attachment
# ===========================================================================


class TestUploadSingleAttachment:
    async def test_success_upload(self, mock_blob_store):
        """Happy path: valid file is uploaded and metadata is returned."""
        upload = _make_upload_file(
            filename="screenshot.png",
            content_type="image/png",
            content=b"x" * 100,
        )
        current_time = datetime.now(UTC)

        public_id, attachment_meta = await _upload_single_attachment(
            attachment=upload,
            ticket_id="T1",
            current_time=current_time,
            allowed_types=ALLOWED_TYPES,
            max_file_size=MAX_FILE_SIZE,
            user_id=USER_ID,
        )

        assert public_id == "support/T1_screenshot.png"
        mock_blob_store.put.assert_awaited_once_with(
            USER_ID,
            public_id,
            b"x" * 100,
            resource_type="auto",
            kind=BlobKind.SUPPORT_ATTACHMENT,
            content_type="image/png",
        )
        assert attachment_meta.filename == "screenshot.png"
        assert attachment_meta.file_size == 100
        assert attachment_meta.content_type == "image/png"
        assert attachment_meta.file_url == mock_blob_store.put.return_value

    async def test_wrong_content_type_raises_400(self):
        """Non-image content type raises 400."""
        upload = _make_upload_file(
            filename="doc.pdf",
            content_type="application/pdf",
        )
        current_time = datetime.now(UTC)

        with pytest.raises(HTTPException) as exc_info:
            await _upload_single_attachment(
                attachment=upload,
                ticket_id="T1",
                current_time=current_time,
                allowed_types=ALLOWED_TYPES,
                max_file_size=MAX_FILE_SIZE,
                user_id=USER_ID,
            )

        assert exc_info.value.status_code == 400
        assert "not allowed" in exc_info.value.detail

    async def test_missing_filename_raises_400(self):
        """Attachment without a filename raises 400."""
        upload = _make_upload_file(filename="", content_type="image/png")
        # UploadFile.filename being falsy (empty string) triggers the check
        upload.filename = ""
        current_time = datetime.now(UTC)

        with pytest.raises(HTTPException) as exc_info:
            await _upload_single_attachment(
                attachment=upload,
                ticket_id="T1",
                current_time=current_time,
                allowed_types=ALLOWED_TYPES,
                max_file_size=MAX_FILE_SIZE,
                user_id=USER_ID,
            )

        assert exc_info.value.status_code == 400
        assert "filenames" in exc_info.value.detail

    async def test_none_filename_raises_400(self):
        """Attachment with None filename raises 400."""
        upload = _make_upload_file(content_type="image/png")
        upload.filename = None
        current_time = datetime.now(UTC)

        with pytest.raises(HTTPException) as exc_info:
            await _upload_single_attachment(
                attachment=upload,
                ticket_id="T1",
                current_time=current_time,
                allowed_types=ALLOWED_TYPES,
                max_file_size=MAX_FILE_SIZE,
                user_id=USER_ID,
            )

        assert exc_info.value.status_code == 400

    async def test_file_too_large_raises_400(self):
        """File exceeding max size raises 400."""
        oversized_content = b"x" * (MAX_FILE_SIZE + 1)
        upload = _make_upload_file(
            filename="big.png",
            content_type="image/png",
            content=oversized_content,
        )
        current_time = datetime.now(UTC)

        with pytest.raises(HTTPException) as exc_info:
            await _upload_single_attachment(
                attachment=upload,
                ticket_id="T1",
                current_time=current_time,
                allowed_types=ALLOWED_TYPES,
                max_file_size=MAX_FILE_SIZE,
                user_id=USER_ID,
            )

        assert exc_info.value.status_code == 400
        assert "exceeds maximum size" in exc_info.value.detail

    async def test_file_exactly_at_max_size_succeeds(self, mock_blob_store):
        """File exactly at max size should succeed."""
        content = b"x" * MAX_FILE_SIZE
        upload = _make_upload_file(
            filename="exact.png",
            content_type="image/png",
            content=content,
        )
        current_time = datetime.now(UTC)

        file_url, _ = await _upload_single_attachment(
            attachment=upload,
            ticket_id="T1",
            current_time=current_time,
            allowed_types=ALLOWED_TYPES,
            max_file_size=MAX_FILE_SIZE,
            user_id=USER_ID,
        )

        assert file_url is not None

    async def test_upload_failure_raises_500(self, mock_blob_store):
        """Cloudinary upload failure raises 500."""
        upload = _make_upload_file(
            filename="fail.png",
            content_type="image/png",
            content=b"data",
        )
        current_time = datetime.now(UTC)

        mock_blob_store.put.side_effect = Exception("Cloudinary down")
        with patch("app.services.support_service.log"):
            with pytest.raises(HTTPException) as exc_info:
                await _upload_single_attachment(
                    attachment=upload,
                    ticket_id="T1",
                    current_time=current_time,
                    allowed_types=ALLOWED_TYPES,
                    max_file_size=MAX_FILE_SIZE,
                    user_id=USER_ID,
                )

        assert exc_info.value.status_code == 500
        assert "Failed to upload" in exc_info.value.detail

    async def test_all_allowed_types_accepted(self, mock_blob_store):
        """Each allowed content type can be uploaded."""
        for ctype in ALLOWED_TYPES:
            upload = _make_upload_file(
                filename=f"file.{ctype.split('/')[-1]}",
                content_type=ctype,
                content=b"data",
            )
            current_time = datetime.now(UTC)

            file_url, meta = await _upload_single_attachment(
                attachment=upload,
                ticket_id="T1",
                current_time=current_time,
                allowed_types=ALLOWED_TYPES,
                max_file_size=MAX_FILE_SIZE,
                user_id=USER_ID,
            )
            assert file_url is not None


# ===========================================================================
# create_support_request
# ===========================================================================


class _LocalTimeDiffersFromUTC(datetime):
    """A datetime stand-in whose local-time now(None) reads a different DATE than its UTC now(UTC), so a non-UTC read is visibly wrong instead of depending on the CI machine's own timezone."""

    UTC_NOW = datetime(2026, 6, 15, 2, 0, tzinfo=UTC)

    @classmethod
    def now(cls, tz: tzinfo | None = None) -> Self:
        if tz is None:
            return cls(2026, 6, 14, 20, 0)  # naive local read: previous day
        return cast(Self, cls.UTC_NOW)


def _assert_ticket_id_shape(ticket_id: str) -> None:
    """Pin the ticket-id shape: GAIA-<UTC yyyymmdd>-<8 uppercase hex chars>."""
    assert re.fullmatch(r"GAIA-\d{8}-[0-9A-F]{8}", ticket_id), ticket_id


def _assert_utc_ticket_id(ticket_id: str) -> None:
    """Pin the shape and that the date segment is the fake clock's UTC date — a local-time read would produce 20260614 here."""
    _assert_ticket_id_shape(ticket_id)
    date_segment = ticket_id.removeprefix("GAIA-").split("-")[0]
    assert date_segment == "20260615", f"ticket id must carry the UTC date, got {ticket_id!r}"


@pytest.fixture
def mock_enqueue():
    """Fake the outbox row the request's unit writes for its emails."""
    with patch("app.services.support_service.outbox_repository") as outbox:
        outbox.add = AsyncMock(return_value=1)
        yield outbox.add


def _owed_emails(stored: SupportRequestDocument) -> object:
    emails = SupportEmails(
        request_id=stored.id, ticket_id=stored.ticket_id, support_emails=SUPPORT_EMAILS
    )
    return call([Owed(payload=emails, key=stored.ticket_id)], user_id=stored.user_id)


class TestCreateSupportRequest:
    async def test_the_request_is_stored_as_filed_and_its_emails_are_queued_once(
        self, mock_support_repo, mock_enqueue, sample_request_data
    ):
        result = await create_support_request(sample_request_data, USER_ID, USER_EMAIL, USER_NAME)

        [(stored,)] = [c.args for c in mock_support_repo.create.await_args_list]
        assert (stored.user_id, stored.user_email, stored.user_name) == (
            USER_ID,
            USER_EMAIL,
            USER_NAME,
        )
        assert (stored.type, stored.title, stored.description, stored.status) == (
            sample_request_data.type,
            sample_request_data.title,
            sample_request_data.description,
            SupportRequestStatus.OPEN,
        )
        assert result.success is True
        assert result.message == (
            "Support request submitted successfully. You will receive an email confirmation shortly."
        )
        assert result.ticket_id == stored.ticket_id
        assert result.support_request is not None and result.support_request.id == stored.id
        assert mock_enqueue.await_args_list == [_owed_emails(stored)]

    async def test_a_failed_save_queues_no_emails_and_captures_nothing(
        self, mock_support_repo, mock_enqueue, sample_request_data
    ):
        mock_support_repo.create.side_effect = RuntimeError("write failed")

        with patch("app.services.support_service.capture") as capture:
            with pytest.raises(RuntimeError, match="write failed"):
                await create_support_request(sample_request_data, USER_ID, USER_EMAIL)

        mock_enqueue.assert_not_awaited()
        capture.assert_not_called()

    async def test_a_request_whose_emails_could_not_be_owed_is_refused_and_not_captured(
        self, mock_support_repo, mock_enqueue, sample_request_data
    ):
        """The emails' outbox row shares the request's transaction: neither lands without the other."""
        mock_enqueue.side_effect = RepositoryError("outbox write failed")

        with patch("app.services.support_service.capture") as capture:
            with pytest.raises(RepositoryError):
                await create_support_request(sample_request_data, USER_ID, USER_EMAIL)

        capture.assert_not_called()

    async def test_a_filed_request_is_captured_once(
        self, mock_support_repo, mock_enqueue, sample_request_data
    ):
        with patch("app.services.support_service.capture") as capture:
            await create_support_request(sample_request_data, USER_ID, USER_EMAIL, USER_NAME)

        capture.assert_called_once_with(
            UserId(USER_ID),
            SupportFormSubmitted(
                request_type=sample_request_data.type.value,
                title_length=len(sample_request_data.title),
                description_length=len(sample_request_data.description),
                attachment_count=0,
            ),
        )

    async def test_a_visitor_request_is_filed_without_a_capture(
        self, mock_support_repo, mock_enqueue, sample_request_data
    ):
        with patch("app.services.support_service.capture") as capture:
            await create_support_request(sample_request_data, None, USER_EMAIL, USER_NAME)

        capture.assert_not_called()
        [(stored,)] = [c.args for c in mock_support_repo.create.await_args_list]
        assert stored.user_id is None

    async def test_the_ticket_id_date_segment_is_read_against_utc(
        self, mock_support_repo, mock_enqueue, sample_request_data
    ):
        with patch("app.services.support_service.datetime", _LocalTimeDiffersFromUTC):
            result = await create_support_request(sample_request_data, USER_ID, USER_EMAIL)

        assert result.ticket_id is not None
        _assert_utc_ticket_id(result.ticket_id)


class TestCreateSupportRequestWithAttachments:
    async def test_the_images_upload_before_the_row_that_owns_them_is_stored(
        self, mock_support_repo, mock_blob_store, mock_enqueue, sample_request_data
    ):
        attachments = [_make_upload_file("a.png"), _make_upload_file("b.png")]

        result = await create_support_request_with_attachments(
            sample_request_data, attachments, USER_ID, USER_EMAIL, USER_NAME
        )

        [(stored,)] = [c.args for c in mock_support_repo.create.await_args_list]
        assert [a.filename for a in stored.attachments] == ["a.png", "b.png"]
        assert mock_blob_store.put.await_count == 2
        mock_blob_store.delete.assert_not_awaited()
        assert mock_enqueue.await_args_list == [_owed_emails(stored)]
        assert result.ticket_id == stored.ticket_id
        assert result.success is True
        assert result.message == (
            "Support request with images submitted successfully. "
            "You will receive an email confirmation shortly."
        )
        assert result.support_request is not None and result.support_request.id == stored.id
        assert (stored.user_id, stored.user_email, stored.user_name) == (
            USER_ID,
            USER_EMAIL,
            USER_NAME,
        )
        uuid.UUID(stored.id)
        uploaded_ids = [c.args[1] for c in mock_blob_store.put.await_args_list]
        assert uploaded_ids == [f"support/{stored.ticket_id}_{n}" for n in ("a.png", "b.png")]

    async def test_a_filed_request_is_captured_once_with_its_attachment_count(
        self, mock_support_repo, mock_blob_store, mock_enqueue, sample_request_data
    ):
        with patch("app.services.support_service.capture") as capture:
            await create_support_request_with_attachments(
                sample_request_data, [_make_upload_file("a.png")], USER_ID, USER_EMAIL
            )

        capture.assert_called_once()
        assert capture.call_args.args[1].attachment_count == 1

    async def test_a_rejected_image_stores_nothing_and_queues_no_emails(
        self, mock_support_repo, mock_blob_store, mock_enqueue, sample_request_data
    ):
        bad = _make_upload_file("a.gif", "image/gif")

        with pytest.raises(HTTPException) as raised:
            await create_support_request_with_attachments(
                sample_request_data, [bad], USER_ID, USER_EMAIL
            )

        assert raised.value.status_code == 400
        mock_support_repo.create.assert_not_awaited()
        mock_enqueue.assert_not_awaited()

    async def test_more_than_the_maximum_images_is_refused(self, sample_request_data):
        attachments = [_make_upload_file(f"img{i}.png") for i in range(MAX_ATTACHMENTS + 1)]

        with pytest.raises(HTTPException) as raised:
            await create_support_request_with_attachments(
                sample_request_data, attachments, USER_ID, USER_EMAIL
            )

        assert raised.value.status_code == 400
        assert str(MAX_ATTACHMENTS) in raised.value.detail

    async def test_a_failed_save_deletes_the_uploaded_images_and_queues_no_emails(
        self, mock_support_repo, mock_blob_store, mock_enqueue, sample_request_data
    ):
        mock_support_repo.create.side_effect = RuntimeError("write failed")

        with pytest.raises(RuntimeError, match="write failed"):
            await create_support_request_with_attachments(
                sample_request_data, [_make_upload_file("a.png")], USER_ID, USER_EMAIL
            )

        [(uploaded_owner, uploaded_id, *_)] = [c.args for c in mock_blob_store.put.await_args_list]
        assert mock_blob_store.delete.await_args_list == [call(uploaded_owner, uploaded_id)]
        assert uploaded_owner == USER_ID
        mock_enqueue.assert_not_awaited()

    async def test_a_request_whose_emails_could_not_be_owed_deletes_its_images(
        self, mock_support_repo, mock_blob_store, mock_enqueue, sample_request_data
    ):
        """The request rolled back with its outbox row, so nothing owns the uploaded images."""
        mock_enqueue.side_effect = RepositoryError("outbox write failed")

        with pytest.raises(RepositoryError):
            await create_support_request_with_attachments(
                sample_request_data, [_make_upload_file("a.png")], USER_ID, USER_EMAIL
            )

        [(uploaded_owner, uploaded_id, *_)] = [c.args for c in mock_blob_store.put.await_args_list]
        assert mock_blob_store.delete.await_args_list == [call(uploaded_owner, uploaded_id)]


# ===========================================================================
# get_user_support_requests
# ===========================================================================


class TestGetUserSupportRequests:
    async def test_success_returns_requests_and_pagination(
        self,
        mock_support_repo,
    ):
        """Returns correctly formatted response with pagination."""
        mock_support_repo.page_for_user.return_value = [_make_support_doc()]
        mock_support_repo.count_for_user_status.return_value = 1

        with patch("app.services.support_service.log"):
            result = await get_user_support_requests(user_id=USER_ID, page=1, per_page=10)

        assert len(result.requests) == 1
        assert isinstance(result.requests[0], SupportRequestResponse)
        assert result.pagination.page == 1
        assert result.pagination.per_page == 10
        assert result.pagination.total == 1
        assert result.pagination.pages == 1

    async def test_with_status_filter(self, mock_support_repo):
        """Status filter is passed through to the repository."""
        mock_support_repo.page_for_user.return_value = []
        mock_support_repo.count_for_user_status.return_value = 0

        with patch("app.services.support_service.log"):
            result = await get_user_support_requests(
                user_id=USER_ID,
                page=1,
                per_page=10,
                status_filter=SupportRequestStatus.RESOLVED,
            )

        # Both the page and count queries receive the status filter.
        assert (
            mock_support_repo.page_for_user.await_args.kwargs["status"]
            is SupportRequestStatus.RESOLVED
        )
        assert (
            mock_support_repo.count_for_user_status.await_args.kwargs["status"]
            is SupportRequestStatus.RESOLVED
        )
        assert mock_support_repo.page_for_user.await_args.args[0] == USER_ID
        assert result.requests == []

    async def test_empty_results(self, mock_support_repo):
        """No matching documents returns empty list."""
        mock_support_repo.page_for_user.return_value = []
        mock_support_repo.count_for_user_status.return_value = 0

        with patch("app.services.support_service.log"):
            result = await get_user_support_requests(user_id=USER_ID, page=1, per_page=10)

        assert result.requests == []
        assert result.pagination.total == 0
        assert result.pagination.pages == 0

    async def test_pagination_calculation(self, mock_support_repo):
        """Pagination pages are calculated correctly with ceiling division."""
        mock_support_repo.page_for_user.return_value = []
        mock_support_repo.count_for_user_status.return_value = 25

        with patch("app.services.support_service.log"):
            result = await get_user_support_requests(user_id=USER_ID, page=2, per_page=10)

        assert result.pagination.pages == 3
        assert result.pagination.page == 2

    async def test_pagination_skip_value(self, mock_support_repo):
        """The repository page query uses the correct skip/limit for page 3."""
        mock_support_repo.page_for_user.return_value = []
        mock_support_repo.count_for_user_status.return_value = 50

        with patch("app.services.support_service.log"):
            await get_user_support_requests(user_id=USER_ID, page=3, per_page=10)

        page_call = mock_support_repo.page_for_user.await_args
        assert page_call.kwargs["skip"] == 20
        assert page_call.kwargs["limit"] == 10

    async def test_db_error_raises_500(self, mock_support_repo):
        """Database error raises 500."""
        mock_support_repo.count_for_user_status.side_effect = Exception("DB error")

        with patch("app.services.support_service.log"):
            with pytest.raises(HTTPException) as exc_info:
                await get_user_support_requests(user_id=USER_ID)

        assert exc_info.value.status_code == 500

    async def test_multiple_documents_returned(self, mock_support_repo):
        """Multiple documents are all converted to response models."""
        docs = [_make_support_doc(request_id=f"id-{i}", ticket_id=f"T-{i}") for i in range(3)]
        mock_support_repo.page_for_user.return_value = docs
        mock_support_repo.count_for_user_status.return_value = 3

        with patch("app.services.support_service.log"):
            result = await get_user_support_requests(user_id=USER_ID, page=1, per_page=10)

        assert len(result.requests) == 3
        for req in result.requests:
            assert isinstance(req, SupportRequestResponse)

    async def test_defaults_are_page_one_and_per_page_ten(self, mock_support_repo):
        """Calling with only user_id uses page=1, per_page=10 end to end."""
        mock_support_repo.page_for_user.return_value = []
        mock_support_repo.count_for_user_status.return_value = 0

        with patch("app.services.support_service.log"):
            result = await get_user_support_requests(user_id=USER_ID)

        page_call = mock_support_repo.page_for_user.await_args
        assert page_call.kwargs["skip"] == 0
        assert page_call.kwargs["limit"] == 10
        assert result.pagination.page == 1
        assert result.pagination.per_page == 10

    async def test_second_page_skip_is_exactly_per_page(self, mock_support_repo):
        """Skip == (page - 1) * per_page exactly: page 2 → skip 10."""
        mock_support_repo.page_for_user.return_value = []
        mock_support_repo.count_for_user_status.return_value = 0

        with patch("app.services.support_service.log"):
            await get_user_support_requests(user_id=USER_ID, page=2, per_page=10)

        page_call = mock_support_repo.page_for_user.await_args
        assert type(page_call.kwargs["skip"]) is int
        assert page_call.kwargs["skip"] == 10

    async def test_pages_ceil_division_boundaries(self, mock_support_repo):
        """Pages is ceil(total / per_page): exact int at each boundary."""
        for total, expected_pages in [(1, 1), (9, 1), (10, 1), (11, 2), (20, 2), (21, 3)]:
            mock_support_repo.page_for_user.return_value = []
            mock_support_repo.count_for_user_status.return_value = total

            with patch("app.services.support_service.log"):
                result = await get_user_support_requests(user_id=USER_ID, page=1, per_page=10)

            assert result.pagination.total == total
            assert result.pagination.pages == expected_pages
            assert isinstance(result.pagination.pages, int)
            assert result.pagination.page == 1
            assert result.pagination.per_page == 10

    async def test_db_error_detail_is_exact(self, mock_support_repo):
        """Database error raises a 500 with the exact detail string."""
        mock_support_repo.count_for_user_status.side_effect = Exception("DB error")

        with patch("app.services.support_service.log"):
            with pytest.raises(HTTPException) as exc_info:
                await get_user_support_requests(user_id=USER_ID)

        assert exc_info.value.status_code == 500
        assert exc_info.value.detail == "Failed to fetch support requests"


# These pin every rollback/attachment log call's message and kwargs exactly.


_COMPENSATION_FAILED_DETAIL = (
    "Email sending failed and automatic cleanup of the support "
    "request also failed. The request may still be stored — "
    "please contact support instead of retrying."
)


class TestProcessAttachmentsPins:
    async def test_empty_attachment_list_returns_two_empty_lists(self):
        assert await _process_attachments([], "GAIA-1", datetime.now(UTC), USER_ID) == ([], [])

    async def test_over_limit_raises_with_exact_detail(self, sample_request_data):
        uploads = [_make_upload_file(filename=f"f{i}.png") for i in range(MAX_ATTACHMENTS + 1)]
        with pytest.raises(HTTPException) as exc:
            await _process_attachments(uploads, "GAIA-1", datetime.now(UTC), USER_ID)
        assert exc.value.status_code == 400
        assert exc.value.detail == f"Maximum {MAX_ATTACHMENTS} images allowed"

    async def test_success_returns_public_ids_and_metadata_in_order(self, mock_blob_store):
        uploads = [_make_upload_file("a.png"), _make_upload_file("b.png")]
        ids, processed = await _process_attachments(uploads, "GAIA-9", datetime.now(UTC), USER_ID)
        assert ids == ["support/GAIA-9_a.png", "support/GAIA-9_b.png"]
        assert len(processed) == 2
        for att in processed:
            assert isinstance(att, SupportAttachment)

    async def test_each_upload_receives_its_attachment_ticket_and_constraints(self):
        """Every per-file task must carry the real ticket id, owner and the module's type/size constraints."""
        now = datetime.now(UTC)
        uploads = [_make_upload_file("a.png"), _make_upload_file("b.png")]
        with patch(
            "app.services.support_service._upload_single_attachment",
            new_callable=AsyncMock,
            return_value=("id", MagicMock(spec=SupportAttachment)),
        ) as upload:
            await _process_attachments(uploads, "GAIA-7", now, USER_ID)

        assert upload.await_count == 2
        first = upload.await_args_list[0].kwargs
        assert first["attachment"] is uploads[0]
        assert first["ticket_id"] == "GAIA-7"
        assert first["current_time"] == now
        assert first["allowed_types"] == ALLOWED_TYPES
        assert first["max_file_size"] == MAX_FILE_SIZE
        assert first["user_id"] == USER_ID

    async def test_results_after_a_failed_upload_are_still_collected_for_cleanup(
        self, mock_blob_store
    ):
        """Files uploaded after a failing one still reached the store and must be cleaned up too, or they're orphaned forever."""
        mock_blob_store.put.side_effect = [
            "https://res.cloudinary.com/demo/support/GAIA-3_a.png",
            RuntimeError("cloudinary down"),
            "https://res.cloudinary.com/demo/support/GAIA-3_c.png",
        ]
        with (
            patch(
                "app.services.support_service._delete_uploaded_files",
                new_callable=AsyncMock,
            ) as delete,
            patch("app.services.support_service.log"),
            pytest.raises(HTTPException),
        ):
            await _process_attachments(
                [
                    _make_upload_file("a.png"),
                    _make_upload_file("b.png"),
                    _make_upload_file("c.png"),
                ],
                "GAIA-3",
                datetime.now(UTC),
                USER_ID,
            )

        assert last_await(delete).args == (
            USER_ID,
            ["support/GAIA-3_a.png", "support/GAIA-3_c.png"],
        )

    async def test_upload_failure_cleans_up_partial_and_reraises(self, mock_blob_store):
        mock_blob_store.put.side_effect = [
            "https://res.cloudinary.com/demo/support/ticket_file.png",
            RuntimeError("cloudinary down"),
        ]
        deleted: list[list[str]] = []

        async def fake_delete(owner_id: str, public_ids: list[str]) -> None:
            deleted.append(list(public_ids))

        # _upload_single_attachment wraps any upload failure into an
        # HTTPException (keeping the original as __cause__) before
        # _process_attachments ever sees it.
        with (
            patch("app.services.support_service._delete_uploaded_files", side_effect=fake_delete),
            pytest.raises(HTTPException) as exc_info,
        ):
            await _process_attachments(
                [_make_upload_file("a.png"), _make_upload_file("b.png")],
                "GAIA-2",
                datetime.now(UTC),
                USER_ID,
            )

        assert exc_info.value.status_code == 500
        assert isinstance(exc_info.value.__cause__, RuntimeError)
        assert str(exc_info.value.__cause__) == "cloudinary down"
        assert deleted == [["support/GAIA-2_a.png"]]


@pytest.mark.parametrize(("sent_today", "goes"), [(9, True), (10, False)])
async def test_a_request_from_a_chat_counts_against_the_same_day_as_the_forms(
    sample_request_data: SupportRequestCreate, sent_today: int, goes: bool
) -> None:
    user = UserDocument(id=USER_ID, email=USER_EMAIL, name=USER_NAME)
    now = datetime(2026, 12, 28, 10, tzinfo=UTC)
    count, create = AsyncMock(return_value=sent_today), AsyncMock(return_value="sent")
    with (
        patch(f"{_SERVICE}.support_request_repository.count_since", count),
        patch(f"{_SERVICE}.create_support_request", create),
        time_machine.travel(now, tick=False),
    ):
        if goes:
            assert await submit_from_chat(user, sample_request_data) == "sent"
        else:
            with pytest.raises(SupportLimitReachedError, match="^10 requests were already sent"):
                await submit_from_chat(user, sample_request_data)
    count.assert_awaited_once_with(USER_ID, now - timedelta(days=1))
    sent = [call.args for call in create.await_args_list]
    assert sent == ([(sample_request_data, USER_ID, USER_EMAIL, USER_NAME)] if goes else [])
