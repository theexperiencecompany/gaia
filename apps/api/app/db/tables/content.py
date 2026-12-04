"""Blog posts, uploaded files, generated artifacts, short links and their reports, URL metadata and support requests."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.db.postgresql import Base
from app.db.tables.columns import (
    USERS_ID,
    members,
    object_id,
    one_of,
    updated_at_column,
    user_id_column,
)
from app.db.tables.conversations import CONVERSATION_ID
from app.models.openui_artifact_models import ArtifactKind
from app.models.short_link_models import (
    ContentRestriction,
    LinkAccess,
    PublishRejection,
    RenderMode,
    ReportReason,
    RevokeReason,
    ShortLinkTargetType,
)
from app.models.support_models import (
    SupportRequestPriority,
    SupportRequestStatus,
    SupportRequestType,
)

#: The live-link predicate the unique live-target indexes are partial on.
_LIVE = "NOT revoked"
_WORKSPACE_FILE = f"target_type = '{ShortLinkTargetType.WORKSPACE_FILE.value}'"
#: The snapshot fields LinkSnapshot requires, set together exactly when a link pins a file.
_SNAPSHOT_REQUIRED = (
    "snapshot_filename",
    "snapshot_mime",
    "snapshot_size_bytes",
    "snapshot_render",
    "snapshot_has_thumbnail",
    "snapshot_max_access",
    "snapshot_published_at",
)
_SNAPSHOT_OPTIONAL = (
    "snapshot_content_id",
    "snapshot_digest",
    "snapshot_rejected",
    "snapshot_restricted_by",
)


class BlogPostRow(Base):
    """One published blog post, addressed by its slug."""

    __tablename__ = "blog"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    slug: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    date: Mapped[str] = mapped_column(Text, nullable=False)
    authors: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    category: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    image: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = updated_at_column()
    search_tsv: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', title || ' ' || content)", persisted=True)
    )

    __table_args__ = (
        object_id(),
        UniqueConstraint("slug"),
        Index("ix_blog_date_category", "date", "category"),
        Index("ix_blog_category", "category"),
        Index("ix_blog_search_tsv", "search_tsv", postgresql_using="gin"),
    )


class FileRow(Base):
    """A file a user uploaded, addressed by its file_id."""

    __tablename__ = "files"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    file_id: Mapped[str] = mapped_column(Text, nullable=False)
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    type: Mapped[str] = mapped_column(Text, nullable=False)
    size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    public_id: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    page_wise_summary: Mapped[dict[str, object] | list[dict[str, object]] | str | None] = (
        mapped_column(
            JSONB,
            comment="The document's per-page summary as the summariser returned it, read and written whole",
        )
    )
    sandbox_path: Mapped[str | None] = mapped_column(Text)
    conversation_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey(CONVERSATION_ID, ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        UniqueConstraint("file_id"),
        Index("ix_files_user_id_conversation_id", "user_id", "conversation_id"),
        Index("ix_files_conversation_id", "conversation_id"),
    )


class ArtifactRow(Base):
    """A generated OpenUI artifact (dashboard, report, plan, ...) and the program that renders it."""

    __tablename__ = "artifacts"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    conversation_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey(CONVERSATION_ID, ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    program: Mapped[str] = mapped_column(Text, nullable=False)
    brief_hash: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    repairs: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        one_of("kind", members(ArtifactKind)),
        Index("ix_artifacts_user_id_created_at", "user_id", "created_at"),
        Index("ix_artifacts_conversation_id", "conversation_id"),
    )


class ShortLinkRow(Base):
    """A heygaia.link capability URL pointing at one of its owner's things, and the file it pins."""

    __tablename__ = "short_links"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    slug: Mapped[str] = mapped_column(Text, nullable=False)
    # The target is polymorphic and outlives what it names (a gone target is the
    # target_deleted state), so none of its ids is a FK.
    target_type: Mapped[str] = mapped_column(Text, nullable=False)
    target_id: Mapped[str | None] = mapped_column(Text)
    target_conversation_id: Mapped[str | None] = mapped_column(Text)
    target_path: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_reason: Mapped[str | None] = mapped_column(Text)
    access: Mapped[str] = mapped_column(Text, nullable=False, server_default="unlisted")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    snapshot_filename: Mapped[str | None] = mapped_column(Text)
    snapshot_mime: Mapped[str | None] = mapped_column(Text)
    snapshot_size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    snapshot_render: Mapped[str | None] = mapped_column(Text)
    snapshot_content_id: Mapped[str | None] = mapped_column(Text)
    snapshot_digest: Mapped[str | None] = mapped_column(Text)
    snapshot_has_thumbnail: Mapped[bool | None] = mapped_column(Boolean)
    snapshot_rejected: Mapped[str | None] = mapped_column(Text)
    snapshot_max_access: Mapped[str | None] = mapped_column(Text)
    snapshot_restricted_by: Mapped[str | None] = mapped_column(Text)
    snapshot_published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    suspended: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        one_of("target_type", members(ShortLinkTargetType)),
        one_of("revoked_reason", members(RevokeReason)),
        one_of("access", members(LinkAccess)),
        one_of("snapshot_render", members(RenderMode)),
        one_of("snapshot_rejected", members(PublishRejection)),
        one_of("snapshot_max_access", members(LinkAccess)),
        one_of("snapshot_restricted_by", members(ContentRestriction)),
        CheckConstraint(
            f"CASE WHEN {_WORKSPACE_FILE}"
            " THEN target_id IS NULL AND target_conversation_id IS NOT NULL"
            " AND target_path IS NOT NULL"
            " ELSE target_id IS NOT NULL AND target_conversation_id IS NULL"
            " AND target_path IS NULL END",
            name="target_shape",
        ),
        CheckConstraint("revoked = (revoked_reason IS NOT NULL)", name="revoked_says_why"),
        CheckConstraint(
            f"num_nonnulls({', '.join(_SNAPSHOT_REQUIRED)}) IN (0, {len(_SNAPSHOT_REQUIRED)})"
            f" AND (snapshot_filename IS NOT NULL OR num_nonnulls({', '.join(_SNAPSHOT_OPTIONAL)}) = 0)",
            name="snapshot_whole",
        ),
        UniqueConstraint("slug"),
        Index(
            "ix_short_links_user_id_target_type_target_id",
            "user_id",
            "target_type",
            "target_id",
            unique=True,
            postgresql_where=text(f"{_LIVE} AND NOT {_WORKSPACE_FILE}"),
        ),
        Index(
            "ix_short_links_user_id_target_conversation_id_target_path",
            "user_id",
            "target_conversation_id",
            "target_path",
            unique=True,
            postgresql_where=text(f"{_LIVE} AND {_WORKSPACE_FILE}"),
        ),
        Index(
            "ix_short_links_target_history",
            "user_id",
            "target_type",
            "target_id",
            "target_conversation_id",
            "target_path",
            "created_at",
        ),
        Index(
            "ix_short_links_snapshot_content_id",
            "snapshot_content_id",
            postgresql_where=text("snapshot_content_id IS NOT NULL"),
        ),
    )


class LinkReportRow(Base):
    """One viewer's report of one short link; a viewer counts once per link."""

    __tablename__ = "link_reports"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    slug: Mapped[str] = mapped_column(
        Text, ForeignKey("short_links.slug", ondelete="CASCADE"), nullable=False
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    # The signed-in reporter's user id, else a keyed hash of address and browser: not a FK.
    reporter_key: Mapped[str] = mapped_column(Text, nullable=False)
    signed_in: Mapped[bool] = mapped_column(Boolean, nullable=False)
    trusted: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        one_of("reason", members(ReportReason)),
        UniqueConstraint("slug", "reporter_key"),
    )


class SearchUrlRow(Base):
    """A scraped URL's preview metadata, cached once per URL."""

    __tablename__ = "search_urls"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    favicon: Mapped[str | None] = mapped_column(Text)
    website_name: Mapped[str | None] = mapped_column(Text)
    website_image: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (object_id(), UniqueConstraint("url"))


class SupportRequestRow(Base):
    """A support request or feature request, from a user or a visitor without an account."""

    __tablename__ = "support_requests"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str | None] = mapped_column(Text, ForeignKey(USERS_ID, ondelete="CASCADE"))
    ticket_id: Mapped[str] = mapped_column(Text, nullable=False)
    user_email: Mapped[str] = mapped_column(Text, nullable=False)
    user_name: Mapped[str | None] = mapped_column(Text)
    type: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="open")
    priority: Mapped[str] = mapped_column(Text, nullable=False, server_default="medium")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tags: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    attachments: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB,
        nullable=False,
        server_default="[]",
        comment="SupportAttachment list uploaded with the request, written once and read whole",
    )
    metadata_: Mapped[dict[str, object]] = mapped_column(
        "metadata",
        JSONB,
        nullable=False,
        server_default="{}",
        comment="Submission context (source, user agent, image count), written once and read whole",
    )
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        one_of("type", members(SupportRequestType)),
        one_of("status", members(SupportRequestStatus)),
        one_of("priority", members(SupportRequestPriority)),
        UniqueConstraint("ticket_id"),
        Index("ix_support_requests_user_id_created_at", "user_id", "created_at"),
    )
