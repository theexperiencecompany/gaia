from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.constants.files import BlobKind, FileKind
from app.models.document_models import OwnedDocument
from app.models.field_types import Int64, MediaType, NonBlankStr, WireJsonObject


class DocumentPageModel(BaseModel):
    """One extracted page: its 1-based number and its text."""

    page_number: int = Field(
        ...,
        gt=0,
    )
    content: str = Field(...)
    # Other metadata fields can be added here


class DocumentSummaryModel(BaseModel):
    """A page's extracted content paired with its summary."""

    data: DocumentPageModel
    summary: str = Field(
        ...,
        max_length=100000,
    )


# A page-wise summary is stored either as one summary (str/dict) or a list of
# per-page summary dicts (``DocumentSummaryModel`` serialised to JSON).
PageWiseSummary = list[WireJsonObject] | WireJsonObject | str | None


class FileDocument(OwnedDocument):
    """A file of a chat as stored in the ``files`` table: an upload, or an image GAIA made there.

    User-scoped and addressed by the business ``file_id`` (a UUID), which keys the
    row. The touch_updated_at trigger stamps ``updated_at`` on every write.
    """

    file_id: NonBlankStr
    kind: FileKind = BlobKind.CHAT_UPLOAD
    filename: str
    type: MediaType
    size: Int64
    url: str
    public_id: NonBlankStr | None = None
    description: str | None = None
    page_wise_summary: PageWiseSummary = None
    sandbox_path: str | None = None
    conversation_id: str | None = None
    created_at: datetime
    updated_at: datetime | None = None


class FileUpdate(BaseModel):
    """Editable file-metadata fields (server-controlled, never the raw payload)."""

    model_config = ConfigDict(extra="forbid")

    filename: str | None = None
    description: str | None = None
    page_wise_summary: PageWiseSummary = None
    # Server-set only: stamped when an upload is attached to the conversation
    # that adopted it. Never accepted from a client update payload.
    conversation_id: str | None = None
    # Server-set only: the /workspace path the bytes were mirrored to. Written
    # by the attach path so the agent reads the real file, never a guess.
    sandbox_path: str | None = None
