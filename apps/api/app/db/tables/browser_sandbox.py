"""Saved browser logins, the browser task history and each user's E2B sandbox."""

from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, Index, Integer, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.constants.browser import BrowserEnd, BrowserLoginSource, BrowserSessionStatus
from app.constants.chat import ConversationSource
from app.db.postgresql import Base
from app.db.tables.column_kinds import IdIssuer, external_id
from app.db.tables.columns import (
    OnDelete,
    created_at_column,
    members,
    object_id,
    one_of,
    owned_reference,
    updated_at_column,
    user_id_column,
)
from app.models.sandbox_models import E2bSandboxState


class BrowserProfileRow(Base):
    """A user's saved login for one site: the encrypted Playwright storage state."""

    __tablename__ = "browser_profiles"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    domain: Mapped[str] = mapped_column(Text, nullable=False)
    storage_state_blob: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = created_at_column()
    source: Mapped[str | None] = mapped_column(Text)
    source_browser: Mapped[str | None] = mapped_column(Text)
    source_ip: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        one_of("source", members(BrowserLoginSource)),
        CheckConstraint(
            "source IS NOT NULL OR (source_browser IS NULL AND source_ip IS NULL)",
            name="provenance_only_when_imported",
        ),
        UniqueConstraint("user_id", "domain"),
        Index("ix_browser_profiles_updated_at", "updated_at"),
    )


class BrowserTaskRow(Base):
    """One finished browser task, kept so its history can replay the steps."""

    __tablename__ = "browser_tasks"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    conversation_id: Mapped[str] = mapped_column(Text, nullable=False)
    task: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    success: Mapped[bool] = mapped_column(Boolean, nullable=False)
    #: Why the browser was released; None for tasks recorded before this was kept.
    end: Mapped[str | None] = mapped_column(Text)
    #: The registrable domain of the last step only the user could take there.
    handoff_domain: Mapped[str | None] = mapped_column(Text)
    #: Released while that step still waited on the user: the site is held.
    user_step_waiting: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    session_id: Mapped[str] = mapped_column(
        Text, nullable=False, **external_id(IdIssuer.BROWSER_HOST)
    )
    steps: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    actions: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    step_goals: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    step_screenshots: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default="{}"
    )
    source: Mapped[str | None] = mapped_column(Text)
    replay_url: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owned_reference(
            "conversation_id", "conversations", OnDelete.CASCADE, parent_key="conversation_id"
        ),
        object_id(),
        one_of("status", members(BrowserSessionStatus)),
        one_of("end", members(BrowserEnd)),
        one_of("source", members(ConversationSource)),
        Index("ix_browser_tasks_user_id_conversation_id", "user_id", "conversation_id"),
        Index("ix_browser_tasks_user_id_created_at", "user_id", "created_at"),
        Index(
            "ix_browser_tasks_user_id_handoff_domain_created_at",
            "user_id",
            "handoff_domain",
            "created_at",
        ),
    )


class E2bSandboxRow(Base):
    """The one E2B sandbox a user's code runs in, and where it stands."""

    __tablename__ = "e2b_sandboxes"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    shard_id: Mapped[int] = mapped_column(Integer, nullable=False, **external_id(IdIssuer.E2B))
    state: Mapped[str] = mapped_column(Text, nullable=False)
    sandbox_id: Mapped[str | None] = mapped_column(Text, **external_id(IdIssuer.E2B))
    template_id: Mapped[str | None] = mapped_column(Text, **external_id(IdIssuer.E2B))
    workspace_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    total_invocations: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = created_at_column()
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # An ISO string, as the model declares it.
    last_canary_ts: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        UniqueConstraint("sandbox_id"),
        object_id(),
        one_of("state", members(E2bSandboxState)),
        UniqueConstraint("user_id"),
        Index("ix_e2b_sandboxes_last_used_at", "last_used_at"),
        Index("ix_e2b_sandboxes_template_id_state", "template_id", "state"),
    )
