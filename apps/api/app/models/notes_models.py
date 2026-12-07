from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.document_models import UserScopedDocument


class NoteModel(BaseModel):
    content: str = Field(
        ...,
        max_length=100000,
    )

    plaintext: str = Field(
        ...,
        max_length=100000,
    )


class NoteResponse(BaseModel):
    id: str
    content: str
    plaintext: str
    auto_created: bool = False
    user_id: str | None = None


class NoteDocument(UserScopedDocument):
    """A stored note; the base stamps created_at/updated_at on write."""

    content: str
    plaintext: str
    auto_created: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime | None = None


class NoteUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str | None = None
    plaintext: str | None = None


class NoteSearchHit(BaseModel):
    """A note matched by a plaintext search."""

    id: str
    plaintext: str
