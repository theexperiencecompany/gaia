"""Columns of a row that holds a rotating refresh credential."""

from abc import abstractmethod
from datetime import datetime
from typing import ClassVar

from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column


class RefreshCredentialMixin:
    """The identity and rotation state of a revocable, rotating refresh credential.

    Only SHA-256 hashes are stored. previous_refresh_token_hash keeps the
    just-rotated value so a replay of it is detectable. Each host names its own
    refresh_retry_prefix, the Redis namespace of its lost-response retry records.
    """

    refresh_retry_prefix: ClassVar[str]

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        if not hasattr(cls, "refresh_retry_prefix"):
            raise TypeError(f"{cls.__name__} must set refresh_retry_prefix")

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    refresh_token_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    previous_refresh_token_hash: Mapped[str | None] = mapped_column(
        String(64), nullable=True, index=True
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    @property
    @abstractmethod
    def is_active(self) -> bool:
        """Whether the credential may still be exchanged; the host decides from its status."""
