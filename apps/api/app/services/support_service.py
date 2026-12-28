"""Support service for handling support requests and email notifications."""

import asyncio
from datetime import UTC, datetime, timedelta
import uuid

from fastapi import HTTPException, UploadFile

from app.constants.files import BlobKind
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.support_requests import support_request_repository
from app.db.unit_of_work import unit_of_work
from app.models.outbox_models import Owed, SupportEmails
from app.models.support_models import (
    SupportAttachment,
    SupportRequestCreate,
    SupportRequestDocument,
    SupportRequestListResponse,
    SupportRequestPagination,
    SupportRequestResponse,
    SupportRequestStatus,
    SupportRequestSubmissionResponse,
)
from app.models.user_models import UserDocument
from app.services.analytics_service import capture
from app.services.blob_store import blob_store
from shared.py.analytics import UserId
from shared.py.analytics.catalog.support import SupportFormSubmitted
from shared.py.wide_events import log

# Support team emails
SUPPORT_EMAILS = [
    "support@heygaia.io",
    "aryan@heygaia.io",
]

#: Requests one person may send in a day and an hour, by form or through GAIA.
SUPPORT_REQUESTS_PER_DAY = 10
SUPPORT_REQUESTS_PER_HOUR = 5

# Attachment constraints
ALLOWED_ATTACHMENT_TYPES = ["image/jpeg", "image/jpg", "image/png", "image/webp"]
MAX_ATTACHMENT_SIZE = 10 * 1024 * 1024  # 10MB
MAX_ATTACHMENTS = 5


async def _delete_uploaded_files(owner_id: str, public_ids: list[str]) -> None:
    """Delete uploaded attachments from the blob store (best-effort per file)."""
    for public_id in public_ids:
        await blob_store().delete(owner_id, public_id)


async def _upload_single_attachment(
    attachment: UploadFile,
    ticket_id: str,
    current_time: datetime,
    allowed_types: list[str],
    max_file_size: int,
    user_id: str,
) -> tuple[str, SupportAttachment]:
    """Upload a single attachment and return (public_id, attachment metadata)."""
    # Validate file type
    content_type = attachment.content_type
    if content_type is None or content_type not in allowed_types:
        raise HTTPException(
            status_code=400,
            detail=f"Only image files are supported. File type {content_type} not allowed. Please use JPG, PNG, or WebP.",
        )

    # Validate filename
    if not attachment.filename:
        raise HTTPException(status_code=400, detail="All images must have filenames")

    # Read and validate file size
    content = await attachment.read()
    if len(content) > max_file_size:
        raise HTTPException(
            status_code=400,
            detail=f"File {attachment.filename} exceeds maximum size of 10MB",
        )

    public_id = f"support/{ticket_id}_{attachment.filename}"
    store = blob_store()
    try:
        store.ensure_ready()
        file_url = await store.put(
            user_id,
            public_id,
            content,
            resource_type="auto",
            kind=BlobKind.SUPPORT_ATTACHMENT,
            content_type=content_type,
        )

        # Create attachment metadata
        attachment_info = SupportAttachment(
            filename=attachment.filename,
            file_size=len(content),
            content_type=content_type,
            file_url=file_url,
            uploaded_at=current_time,
        )

        return public_id, attachment_info

    except Exception as e:
        log.error(
            "Failed to upload image",
            filename=attachment.filename,
            error=str(e),
            error_type=type(e).__name__,
            ticket_id=ticket_id,
        )
        raise HTTPException(
            status_code=500,
            detail=f"Failed to upload image {attachment.filename}",
        ) from e


async def _process_attachments(
    attachments: list[UploadFile],
    ticket_id: str,
    current_time: datetime,
    user_id: str,
) -> tuple[list[str], list[SupportAttachment]]:
    """Validate and upload all attachments in parallel.

    On any failure, files that were already uploaded are deleted before the
    error propagates. Returns (uploaded public ids, attachment metadata).
    """
    if not attachments:
        return [], []

    if len(attachments) > MAX_ATTACHMENTS:
        raise HTTPException(
            status_code=400,
            detail=f"Maximum {MAX_ATTACHMENTS} images allowed",
        )

    attachment_ids: list[str] = []
    processed_attachments: list[SupportAttachment] = []

    try:
        upload_tasks = [
            _upload_single_attachment(
                attachment=attachment,
                ticket_id=ticket_id,
                current_time=current_time,
                allowed_types=ALLOWED_ATTACHMENT_TYPES,
                max_file_size=MAX_ATTACHMENT_SIZE,
                user_id=user_id,
            )
            for attachment in attachments
        ]

        # Execute all uploads in parallel; collect every outcome so files
        # uploaded before a failure are still cleaned up.
        upload_results = await asyncio.gather(*upload_tasks, return_exceptions=True)

        first_error: BaseException | None = None
        for upload_result in upload_results:
            if isinstance(upload_result, BaseException):
                if first_error is None:
                    first_error = upload_result
                continue
            public_id, attachment_metadata = upload_result
            attachment_ids.append(public_id)
            processed_attachments.append(attachment_metadata)

        if first_error is not None:
            raise first_error

        log.info(
            "Successfully uploaded files in parallel for ticket",
            attachment_count=len(attachment_ids),
            ticket_id=ticket_id,
        )
    except Exception:
        # Clean up any files that were successfully uploaded before the failure
        if attachment_ids:
            log.info(
                "Cleaning up partially uploaded files for ticket",
                attachment_count=len(attachment_ids),
                ticket_id=ticket_id,
            )
            await _delete_uploaded_files(user_id, attachment_ids)

        # Re-raise the original exception (could be HTTPException from validation or upload error)
        raise

    return attachment_ids, processed_attachments


def _new_ticket_id() -> str:
    return f"GAIA-{datetime.now(UTC).strftime('%Y%m%d')}-{str(uuid.uuid4())[:8].upper()}"


@unit_of_work
async def _save_request(support_request: SupportRequestDocument) -> SupportRequestDocument:
    """Store a request and owe its emails in the same transaction; the outbox queues them once it commits.

    A failed email never touches the stored row: the outbox and the email jobs retry on their own.
    """
    created = await support_request_repository.create(support_request)
    emails = SupportEmails(
        request_id=created.id, ticket_id=created.ticket_id, support_emails=SUPPORT_EMAILS
    )
    await outbox_repository.add(
        [Owed(payload=emails, key=created.ticket_id)], user_id=created.user_id
    )
    return created


async def create_support_request(
    request_data: SupportRequestCreate,
    user_id: str | None,
    user_email: str,
    user_name: str | None = None,
) -> SupportRequestSubmissionResponse:
    """Store a new support request and queue its email notifications.

    user_id is None for a visitor without an account.
    """
    log.set(component="support_service", user_id=user_id)
    ticket_id = _new_ticket_id()
    created = await _save_request(
        SupportRequestDocument(
            id=str(uuid.uuid4()),
            ticket_id=ticket_id,
            user_id=user_id,
            user_email=user_email,
            user_name=user_name,
            type=request_data.type,
            title=request_data.title,
            description=request_data.description,
            created_at=datetime.now(UTC),
        )
    )
    log.info("Support request created", ticket_id=ticket_id, user_id=user_id)
    _capture_submitted(user_id, request_data, attachment_count=0)
    return SupportRequestSubmissionResponse(
        success=True,
        message="Support request submitted successfully. You will receive an email confirmation shortly.",
        ticket_id=ticket_id,
        support_request=SupportRequestResponse.model_validate(created.model_dump()),
    )


async def create_support_request_with_attachments(
    request_data: SupportRequestCreate,
    attachments: list[UploadFile],
    user_id: str,
    user_email: str,
    user_name: str | None = None,
) -> SupportRequestSubmissionResponse:
    """Store a new support request with image attachments and queue its email notifications.

    The images upload first, so a failed upload stores nothing; if the save then fails the
    uploaded images are deleted. Once the row has committed it owns them.
    """
    log.set(
        component="support_service",
        user_id=user_id,
        attachment_count=len(attachments),
    )
    ticket_id = _new_ticket_id()
    current_time = datetime.now(UTC)
    attachment_ids, processed_attachments = await _process_attachments(
        attachments, ticket_id, current_time, user_id
    )
    try:
        created = await _save_request(
            SupportRequestDocument(
                id=str(uuid.uuid4()),
                ticket_id=ticket_id,
                user_id=user_id,
                user_email=user_email,
                user_name=user_name,
                type=request_data.type,
                title=request_data.title,
                description=request_data.description,
                created_at=current_time,
                attachments=processed_attachments,
            )
        )
    except Exception:
        await _delete_uploaded_files(user_id, attachment_ids)
        raise
    log.info(
        "Support request with images created",
        processed_attachments_count=len(processed_attachments),
        ticket_id=ticket_id,
        user_id=user_id,
    )
    _capture_submitted(user_id, request_data, attachment_count=len(attachments))
    return SupportRequestSubmissionResponse(
        success=True,
        message="Support request with images submitted successfully. You will receive an email confirmation shortly.",
        ticket_id=ticket_id,
        support_request=SupportRequestResponse.model_validate(created.model_dump()),
    )


class SupportLimitReachedError(Exception):
    """The user has sent as many requests today as one person may."""


async def submit_from_chat(
    user: UserDocument, request_data: SupportRequestCreate
) -> SupportRequestSubmissionResponse:
    """Send a request GAIA wrote for the user, within the same daily limit their own form has."""
    day_ago = datetime.now(UTC) - timedelta(days=1)
    if await support_request_repository.count_since(user.id, day_ago) >= SUPPORT_REQUESTS_PER_DAY:
        raise SupportLimitReachedError(
            f"{SUPPORT_REQUESTS_PER_DAY} requests were already sent today; the team has them all"
        )
    return await create_support_request(request_data, user.id, user.email, user.name)


def _capture_submitted(
    user_id: str | None, request_data: SupportRequestCreate, attachment_count: int
) -> None:
    """Capture a filed request; a visitor without an account has no analytics identity."""
    if user_id:
        capture(
            UserId(user_id),
            SupportFormSubmitted(
                request_type=request_data.type.value,
                title_length=len(request_data.title),
                description_length=len(request_data.description),
                attachment_count=attachment_count,
            ),
        )


async def get_user_support_requests(
    user_id: str,
    page: int = 1,
    per_page: int = 10,
    status_filter: SupportRequestStatus | None = None,
) -> SupportRequestListResponse:
    """Get paginated support requests for a user."""
    try:
        skip = (page - 1) * per_page

        total = await support_request_repository.count_for_user_status(
            user_id, status=status_filter
        )
        docs = await support_request_repository.page_for_user(
            user_id, status=status_filter, skip=skip, limit=per_page
        )

        support_requests = [SupportRequestResponse.model_validate(doc.model_dump()) for doc in docs]

        return SupportRequestListResponse(
            requests=support_requests,
            pagination=SupportRequestPagination(
                page=page,
                per_page=per_page,
                total=total,
                pages=(total + per_page - 1) // per_page,
            ),
        )

    except Exception as e:
        log.error(
            "Error fetching user support requests",
            error=str(e),
            error_type=type(e).__name__,
            user_id=user_id,
        )
        raise HTTPException(status_code=500, detail="Failed to fetch support requests") from e
