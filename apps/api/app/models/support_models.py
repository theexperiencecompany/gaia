"""Support request models for the GAIA API."""

from datetime import UTC, datetime
from enum import Enum
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field

from app.models.document_models import StoredDocument
from app.schemas.common import ResponseModel
from app.utils.email_utils import canonical_email


class SupportRequestType(str, Enum):
    """Types of support requests."""

    SUPPORT = "support"
    FEATURE = "feature"


class SupportRequestSource(str, Enum):
    """Which form a support request came in through, stored in its metadata."""

    WEB_FORM = "web_form"
    WEB_FORM_WITH_IMAGES = "web_form_with_images"
    PUBLIC_CONTACT_FORM = "public_contact_form"


class SupportRequestStatus(str, Enum):
    """Status of support requests."""

    OPEN = "open"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    CLOSED = "closed"


class SupportRequestPriority(str, Enum):
    """Priority levels for support requests."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"


class SupportAttachment(BaseModel):
    """Model for support request attachments."""

    filename: str = Field(..., description="Original filename")
    file_size: int = Field(..., description="File size in bytes")
    content_type: str = Field(..., description="MIME type of the file")
    file_url: str | None = Field(None, description="URL to access the file")
    uploaded_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        description="Upload timestamp",
    )


class SupportRequestCreate(BaseModel):
    """Request model for creating a support request."""

    type: SupportRequestType = Field(..., description="Type of request (support or feature)")
    title: str = Field(..., min_length=1, max_length=200, description="Title of the request")
    description: str = Field(
        ..., min_length=10, max_length=5000, description="Detailed description"
    )


class PublicSupportRequestCreate(SupportRequestCreate):
    """A contact-form request that may come from a visitor with no GAIA session."""

    email: EmailStr | None = Field(
        None, description="Where to reply; required unless the caller is signed in with an email"
    )
    name: str | None = Field(None, max_length=100, description="Optional name to address")
    turnstile_token: str = Field(
        ..., min_length=1, max_length=2048, description="Cloudflare Turnstile response token"
    )


class SupportRequestResponse(BaseModel):
    """Response model for support requests."""

    id: str = Field(..., description="Unique identifier for the support request")
    ticket_id: str = Field(..., description="Human-readable ticket ID")
    user_id: str | None = Field(
        ..., description="ID of the user who created the request; null for a visitor"
    )
    user_email: str = Field(..., description="Email of the user who created the request")
    user_name: str | None = Field(None, description="Name of the user who created the request")
    type: SupportRequestType = Field(..., description="Type of request")
    title: str = Field(..., description="Title of the request")
    description: str = Field(..., description="Description of the request")
    status: SupportRequestStatus = Field(
        default=SupportRequestStatus.OPEN, description="Current status"
    )
    priority: SupportRequestPriority = Field(
        default=SupportRequestPriority.MEDIUM, description="Priority level"
    )
    created_at: datetime = Field(..., description="Creation timestamp")
    updated_at: datetime = Field(..., description="Last update timestamp")
    resolved_at: datetime | None = Field(None, description="Resolution timestamp")
    tags: list[str] = Field(default_factory=list, description="Tags for categorization")
    metadata: dict[str, Any] = Field(default_factory=dict, description="Additional metadata")
    attachments: list[SupportAttachment] = Field(
        default_factory=list, description="File attachments"
    )


class SupportRequestSubmissionResponse(BaseModel):
    """Response model for support request submission."""

    success: bool = Field(..., description="Whether the submission was successful")
    message: str = Field(..., description="Response message")
    ticket_id: str | None = Field(None, description="Generated ticket ID")
    support_request: SupportRequestResponse | None = Field(
        None, description="Created support request details"
    )


class SupportTicketDraft(ResponseModel):
    """The support_ticket_data card's payload: a ticket the user reviews before submitting it."""

    type: SupportRequestType
    title: str
    description: str
    user_name: str
    user_email: str


class SupportRequestPagination(BaseModel):
    """Pagination envelope for a page of support requests."""

    page: int = Field(..., description="Current page number (1-based)")
    per_page: int = Field(..., description="Items per page")
    total: int = Field(..., description="Total number of matching requests")
    pages: int = Field(..., description="Total number of pages")


class SupportRequestListResponse(BaseModel):
    """Response model for a paginated list of a user's support requests."""

    requests: list[SupportRequestResponse] = Field(..., description="Requests on this page")
    pagination: SupportRequestPagination = Field(..., description="Pagination info")


class SupportRateLimitWindow(BaseModel):
    """One configured rate-limit window for support request submission."""

    limit: int = Field(..., description="Maximum submissions allowed in the window")
    window: str = Field(..., description="Human-readable window length")


class SupportRateLimits(BaseModel):
    """The rate-limit windows enforced on support request submission."""

    hourly: SupportRateLimitWindow
    daily: SupportRateLimitWindow


class SupportRateLimitStatusResponse(BaseModel):
    """Response model for the support rate-limit status endpoint."""

    limits: SupportRateLimits = Field(..., description="Configured limits")
    note: str = Field(..., description="How the limits are applied")


class SupportEmailNotification(BaseModel):
    """Model for email notification data."""

    user_name: str
    user_email: str
    ticket_id: str
    type: SupportRequestType
    title: str
    description: str
    created_at: datetime
    support_emails: list[EmailStr]
    attachments: list[SupportAttachment] = []


class SupportRequestDocument(StoredDocument):
    """A support request as stored in the ``support_requests`` table.

    ``id`` is a caller-minted UUID (string, not
    ObjectId). ``user_id`` is None for a visitor who wrote in without an account.
    The touch_updated_at trigger stamps ``updated_at`` on every write.
    """

    # Defaulted: the base drops None fields on insert, so a visitor's row has no user_id key.
    user_id: str | None = None
    ticket_id: str
    user_email: Annotated[str, AfterValidator(canonical_email)]
    user_name: str | None = None
    type: SupportRequestType
    title: str
    description: str
    status: SupportRequestStatus = SupportRequestStatus.OPEN
    priority: SupportRequestPriority = SupportRequestPriority.MEDIUM
    created_at: datetime
    updated_at: datetime | None = None
    resolved_at: datetime | None = None
    tags: list[str] = Field(default_factory=list)
    attachments: list[SupportAttachment] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class SupportRequestUpdate(BaseModel):
    """Mutable fields of a support request (triage/resolution)."""

    model_config = ConfigDict(extra="forbid")

    status: SupportRequestStatus | None = None
    priority: SupportRequestPriority | None = None
    resolved_at: datetime | None = None
