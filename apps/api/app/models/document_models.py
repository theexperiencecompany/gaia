"""Base models of every stored document; a leaf, so any model can extend them without the db layer."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, field_validator

from app.models.field_types import UnassignedObjectIdStr


class Document(BaseModel):
    """Base for every repository document model.

    ``extra="ignore"`` so a legacy document with stray fields still reads (the
    write side is fully controlled by the update model's ``extra="forbid"``).
    A document whose table is keyed by a business key (a conversation_id, a file_id)
    extends this directly and carries no surrogate id.
    """

    model_config = ConfigDict(extra="ignore")

    @field_validator("*", mode="after")
    @classmethod
    def _timestamps_carry_a_zone(cls, value: object) -> object:
        """Refuse a naive datetime: every stored timestamp is timestamptz, which reads it back in the session's zone."""
        if isinstance(value, datetime) and value.tzinfo is None:
            raise ValueError("a stored timestamp must carry a time zone")
        return value


class StoredDocument(Document):
    """A document keyed by its row id."""

    id: UnassignedObjectIdStr = ""


class OwnedDocument(Document):
    """A document a user owns, keyed by a business key of its own."""

    user_id: str


class UserScopedDocument(StoredDocument, OwnedDocument):
    """A document a user owns, keyed by its row id."""
