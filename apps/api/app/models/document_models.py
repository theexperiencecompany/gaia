"""Base models of every stored document; a leaf, so any model can extend them without the db layer."""

from pydantic import BaseModel, ConfigDict


class Document(BaseModel):
    """Base for every repository document model.

    ``extra="ignore"`` so a legacy document with stray fields still reads (the
    write side is fully controlled by the update model's ``extra="forbid"``).
    A document whose table is keyed by a business key (a conversation_id, a file_id)
    extends this directly and carries no surrogate id.
    """

    model_config = ConfigDict(extra="ignore")


class StoredDocument(Document):
    """A document keyed by its row id."""

    id: str = ""


class OwnedDocument(Document):
    """A document a user owns, keyed by a business key of its own."""

    user_id: str


class UserScopedDocument(StoredDocument, OwnedDocument):
    """A document a user owns, keyed by its row id."""
