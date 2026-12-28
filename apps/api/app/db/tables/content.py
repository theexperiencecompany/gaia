"""Uploaded files, generated artifacts, short links and their reports, URL metadata and support requests."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    ForeignKey,
    Index,
    Integer,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    and_,
    column,
    not_,
    text,
)
from sqlalchemy.orm import Mapped
from sqlalchemy.sql.elements import ColumnElement

from app.db.postgresql import Base
from app.db.tables.column_kinds import own_handle
from app.db.tables.columns import (
    USERS_ID,
    AwareDateTime,
    OnDelete,
    canonical_email,
    created_at_column,
    jsonb,
    mapped_column,
    media_type,
    members,
    not_blank,
    object_id,
    one_of,
    owned_reference,
    owner_key,
    updated_at_column,
    user_id_column,
)
from app.db.timeline_rules import NotRecorded, Records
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
    SupportRequestStatus,
    SupportRequestType,
)

#: The live-link predicate the unique live-target indexes are partial on.
_LIVE: ColumnElement[bool] = not_(column("revoked", Boolean))
_WORKSPACE_FILE = f"target_type = '{ShortLinkTargetType.WORKSPACE_FILE.value}'"
#: The column each record target's id is stored in: a key to its kind's table.
RECORD_TARGET_COLUMNS: dict[ShortLinkTargetType, str] = {
    ShortLinkTargetType.TODO_DELIVERABLE: "target_todo_id",
    ShortLinkTargetType.BRIEFING: "target_briefing_id",
    ShortLinkTargetType.WORKFLOW_RUN: "target_execution_id",
    ShortLinkTargetType.OPENUI_ARTIFACT: "target_artifact_id",
}
#: The key column of every target kind; only its own kind's may be set.
_TARGET_KEYS = {
    **RECORD_TARGET_COLUMNS,
    ShortLinkTargetType.WORKSPACE_FILE: "target_conversation_id",
}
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


class FileRow(Base):
    """A file a user uploaded, addressed by its file_id."""

    __tablename__ = "files"
    timeline = Records("file", name="filename", changes=["type"], id="file_id")

    user_id: Mapped[str] = user_id_column()
    file_id: Mapped[str] = mapped_column(Text, nullable=False)
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    type: Mapped[str] = mapped_column(Text, nullable=False)
    size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    public_id: Mapped[str | None] = mapped_column(Text, **own_handle())
    description: Mapped[str | None] = mapped_column(Text)
    page_wise_summary: Mapped[dict[str, object] | list[dict[str, object]] | str | None] = (
        mapped_column(
            jsonb(),
            comment="The document's per-page summary as the summariser returned it, read and written whole",
        )
    )
    sandbox_path: Mapped[str | None] = mapped_column(Text)
    # A chat's files and artifacts go with the chat.
    conversation_id: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        not_blank("description"),
        media_type("type"),
        UniqueConstraint("public_id"),
        owner_key("file_id"),
        owned_reference(
            "conversation_id", "conversations", OnDelete.CASCADE, parent_key="conversation_id"
        ),
        PrimaryKeyConstraint("file_id"),
        Index("ix_files_user_id_conversation_id", "user_id", "conversation_id"),
        Index("ix_files_conversation_id", "conversation_id"),
    )


class ArtifactRow(Base):
    """A generated OpenUI artifact (dashboard, report, plan, ...) and the program that renders it."""

    __tablename__ = "artifacts"
    timeline = Records("page", name="title", changes=["kind"])

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    # A chat's files and artifacts go with the chat.
    conversation_id: Mapped[str | None] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    program: Mapped[str] = mapped_column(Text, nullable=False)
    brief_hash: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    repairs: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owned_reference(
            "conversation_id", "conversations", OnDelete.CASCADE, parent_key="conversation_id"
        ),
        object_id(),
        owner_key(),
        one_of("kind", members(ArtifactKind)),
        Index("ix_artifacts_user_id_created_at", "user_id", "created_at"),
    )


class ShortLinkRow(Base):
    """A heygaia.link capability URL pointing at one of its owner's things, and the file it pins."""

    __tablename__ = "short_links"
    timeline = Records(
        "link",
        name="target_type",
        changes=["access", "revoked", "revoked_reason", "suspended", "expires_at"],
        id="slug",
    )

    user_id: Mapped[str] = user_id_column()
    slug: Mapped[str] = mapped_column(Text, nullable=False)
    target_type: Mapped[str] = mapped_column(Text, nullable=False)
    # Deleting a target clears its key: the link stays, the tombstone that answers 410 for it.
    target_todo_id: Mapped[str | None] = mapped_column(Text)
    target_briefing_id: Mapped[str | None] = mapped_column(Text)
    target_execution_id: Mapped[str | None] = mapped_column(Text)
    target_artifact_id: Mapped[str | None] = mapped_column(Text)
    target_conversation_id: Mapped[str | None] = mapped_column(Text)
    #: A workspace file's path in its chat's workspace, kept when the chat goes.
    target_path: Mapped[str | None] = mapped_column(Text)
    #: The placeholder id of the target the link was minted for (target_short_id), kept when the target goes.
    short_id: Mapped[str | None] = mapped_column(Text, **own_handle())
    created_at: Mapped[datetime] = created_at_column()
    revoked: Mapped[bool] = mapped_column(
        Boolean, Computed("revoked_reason IS NOT NULL", persisted=True), nullable=False
    )
    revoked_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    revoked_reason: Mapped[str | None] = mapped_column(Text)
    access: Mapped[str] = mapped_column(Text, nullable=False, server_default="unlisted")
    expires_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    snapshot_filename: Mapped[str | None] = mapped_column(Text)
    snapshot_mime: Mapped[str | None] = mapped_column(Text)
    snapshot_size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    snapshot_render: Mapped[str | None] = mapped_column(Text)
    snapshot_content_id: Mapped[str | None] = mapped_column(Text, **own_handle())
    snapshot_digest: Mapped[str | None] = mapped_column(Text)
    snapshot_has_thumbnail: Mapped[bool | None] = mapped_column(Boolean)
    snapshot_rejected: Mapped[str | None] = mapped_column(Text)
    snapshot_max_access: Mapped[str | None] = mapped_column(Text)
    snapshot_restricted_by: Mapped[str | None] = mapped_column(Text)
    snapshot_published_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    suspended: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        one_of("target_type", members(ShortLinkTargetType)),
        one_of("revoked_reason", members(RevokeReason)),
        one_of("access", members(LinkAccess)),
        one_of("snapshot_render", members(RenderMode)),
        one_of("snapshot_rejected", members(PublishRejection)),
        one_of("snapshot_max_access", members(LinkAccess)),
        one_of("snapshot_restricted_by", members(ContentRestriction)),
        owned_reference("target_todo_id", "todos", OnDelete.SET_NULL),
        owned_reference("target_briefing_id", "briefings", OnDelete.SET_NULL),
        owned_reference(
            "target_execution_id",
            "workflow_executions",
            OnDelete.SET_NULL,
            parent_key="execution_id",
        ),
        owned_reference("target_artifact_id", "artifacts", OnDelete.SET_NULL),
        owned_reference(
            "target_conversation_id",
            "conversations",
            OnDelete.SET_NULL,
            parent_key="conversation_id",
        ),
        CheckConstraint(
            " AND ".join(
                f"(target_type = '{kind}' OR {column} IS NULL)"
                for kind, column in _TARGET_KEYS.items()
            )
            + f" AND ({_WORKSPACE_FILE} OR target_path IS NULL)"
            " AND (target_conversation_id IS NULL OR target_path IS NOT NULL)",
            name="target_shape",
        ),
        CheckConstraint(
            f"num_nonnulls({', '.join(_SNAPSHOT_REQUIRED)}) IN (0, {len(_SNAPSHOT_REQUIRED)})"
            f" AND (snapshot_filename IS NOT NULL OR num_nonnulls({', '.join(_SNAPSHOT_OPTIONAL)}) = 0)",
            name="snapshot_whole",
        ),
        PrimaryKeyConstraint("slug"),
        # One live link per target, and each target's links newest first.
        *(
            index
            for key in RECORD_TARGET_COLUMNS.values()
            for index in (
                Index(
                    f"ix_short_links_user_id_{key}",
                    "user_id",
                    key,
                    unique=True,
                    postgresql_where=and_(column(key).is_not(None), _LIVE),
                ),
                Index(
                    f"ix_short_links_user_id_{key}_created_at",
                    "user_id",
                    key,
                    "created_at",
                    postgresql_where=column(key).is_not(None),
                ),
            )
        ),
        Index(
            "ix_short_links_user_id_target_conversation_id_target_path",
            "user_id",
            "target_conversation_id",
            "target_path",
            unique=True,
            postgresql_where=_LIVE,
        ),
        Index(
            "ix_short_links_file_history",
            "user_id",
            "target_conversation_id",
            "target_path",
            "created_at",
            postgresql_where=text("target_conversation_id IS NOT NULL"),
        ),
        Index(
            "ix_short_links_user_id_short_id",
            "user_id",
            "short_id",
            unique=True,
            postgresql_where=and_(_LIVE, column("short_id").is_not(None)),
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
    timeline = NotRecorded("a stranger's report about a link; suspending the link is recorded")

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    slug: Mapped[str] = mapped_column(
        Text, ForeignKey("short_links.slug", ondelete="CASCADE"), nullable=False
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    # The signed-in reporter's user id, else a keyed hash of address and browser: not a FK.
    reporter_key: Mapped[str] = mapped_column(Text, nullable=False)
    signed_in: Mapped[bool] = mapped_column(Boolean, nullable=False)
    trusted: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        one_of("reason", members(ReportReason)),
        UniqueConstraint("slug", "reporter_key"),
    )


class SearchUrlRow(Base):
    """A scraped URL's preview metadata, cached once per URL."""

    __tablename__ = "search_urls"
    timeline = NotRecorded("a cache of page previews")

    url: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    favicon: Mapped[str | None] = mapped_column(Text)
    website_name: Mapped[str | None] = mapped_column(Text)
    website_image: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        not_blank("description"),
        PrimaryKeyConstraint("url"),
    )


class SupportRequestRow(Base):
    """A support request or feature request, from a user or a visitor without an account."""

    __tablename__ = "support_requests"
    timeline = Records("support_request", name="title", changes=["type", "status", "ticket_id"])

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str | None] = mapped_column(Text, ForeignKey(USERS_ID, ondelete="CASCADE"))
    ticket_id: Mapped[str] = mapped_column(Text, nullable=False, **own_handle())
    user_email: Mapped[str] = mapped_column(Text, nullable=False)
    user_name: Mapped[str | None] = mapped_column(Text)
    type: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="open")
    created_at: Mapped[datetime] = created_at_column()
    attachments: Mapped[list[dict[str, object]]] = mapped_column(
        jsonb(),
        nullable=False,
        server_default="[]",
        comment="SupportAttachment list uploaded with the request, written once and read whole",
    )
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        canonical_email("user_email"),
        one_of("type", members(SupportRequestType)),
        one_of("status", members(SupportRequestStatus)),
        UniqueConstraint("ticket_id"),
        Index("ix_support_requests_user_id_created_at", "user_id", "created_at"),
    )
