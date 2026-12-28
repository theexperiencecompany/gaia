"""SQLAlchemy models for the GAIA memory engine (canonical Postgres store).

PostgreSQL is the source of truth for memories: fact records with
supersession lineage, full-text search, entities, graph edges, episodic
memory, and core documents. The dense vectors live in sibling pgvector tables.
"""

from datetime import date, datetime
import re
import typing
from typing import Any
import uuid

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    Computed,
    Date,
    Float,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    cast,
    text,
)
from sqlalchemy.dialects.postgresql import TSVECTOR, UUID
from sqlalchemy.orm import Mapped, relationship
from sqlalchemy.sql import func

from app.constants.memory import (
    DEFAULT_MEMORY_IMPORTANCE,
    EMBEDDING_MODELS,
    MemoryDocType,
    MemoryEntityType,
    MemoryKind,
    MemoryRelationType,
    MemoryShelfLife,
    MemorySourceType,
    PassageKind,
)
from app.db.postgresql import Base
from app.db.tables.column_kinds import Author, free_label
from app.db.tables.columns import (
    USERS_ID,
    AwareDateTime,
    OnDelete,
    created_at_column,
    half_vector,
    mapped_column,
    members,
    not_blank,
    one_of,
    owned_reference,
    owner_key,
    updated_at_column,
    user_id_column,
    vector,
)
from app.db.timeline_rules import NotRecorded, Records

UUID_DEFAULT = "uuidv7()"


# Weighted FTS document: content carries weight A, the category folder path
# weight B (slashes become spaces so each folder segment is a lexeme).
_MEMORY_SEARCH_TSV = (
    "setweight(to_tsvector('english', content), 'A') || "
    "setweight(to_tsvector('english', replace(category_path, '/', ' ')), 'B')"
)

#: Any script, unstemmed: a user writes in whatever language they like.
_SAID_TSV = "CASE WHEN kind = 'said' THEN to_tsvector('simple', content) END"

_MEMORY_ID_FK = "memories.id"


class MemoryRecord(Base):
    """An atomic memory: a semantic fact or an experience.

    Never hard-deleted from agent flows. Contradictions create a new row
    linked via parent_id/root_id with relation_type='updates'
    and flip the old row's is_latest to False. User-initiated deletes
    set is_forgotten=True.
    """

    __tablename__ = "memories"
    timeline = Records(
        "memory", name="kind", changes=["is_forgotten", "forget_reason"], mentions=["content"]
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text(UUID_DEFAULT)
    )
    # No single-column index: ix_memories_user_latest/_category/_created all lead with user_id.
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    # MemoryShelfLife. Decides expiry (see ingestion._forget_after) and which
    # rows may feed a core document — a value that was only true "as of" a
    # moment must never be consolidated into the always-injected identity doc.
    shelf_life: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default=MemoryShelfLife.DURABLE.value,
        server_default=MemoryShelfLife.DURABLE.value,
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    category_path: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    occurred_start: Mapped[datetime | None] = mapped_column(AwareDateTime(), nullable=True)
    occurred_end: Mapped[datetime | None] = mapped_column(AwareDateTime(), nullable=True)
    mentioned_at: Mapped[datetime] = mapped_column(
        AwareDateTime(), default=func.now(), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_latest: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    root_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    relation_type: Mapped[str | None] = mapped_column(Text, nullable=True)  # MemoryRelationType
    is_forgotten: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    forget_after: Mapped[datetime | None] = mapped_column(AwareDateTime(), nullable=True)
    forget_reason: Mapped[str | None] = mapped_column(Text, **free_label(Author.MODEL))
    source_type: Mapped[str] = mapped_column(Text, nullable=False)
    #: The conversation the memory was learned from, while it exists.
    source_conversation_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    importance: Mapped[float] = mapped_column(
        Float(), default=DEFAULT_MEMORY_IMPORTANCE, nullable=False
    )
    search_tsv: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed(_MEMORY_SEARCH_TSV, persisted=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owner_key(),
        owned_reference("parent_id", "memories", OnDelete.SET_NULL),
        owned_reference("root_id", "memories", OnDelete.SET_NULL),
        owned_reference(
            "source_conversation_id",
            "conversations",
            OnDelete.SET_NULL,
            parent_key="conversation_id",
        ),
        Index("ix_memories_user_latest", "user_id", "is_latest"),
        Index("ix_memories_user_category", "user_id", "category_path"),
        Index("ix_memories_user_created", "user_id", "created_at"),
        Index("ix_memories_search_tsv", "search_tsv", postgresql_using="gin"),
        # The nightly expiry sweep: only rows that can still expire.
        Index(
            "ix_memories_forget_after",
            "forget_after",
            postgresql_where=text("is_forgotten IS FALSE AND forget_after IS NOT NULL"),
        ),
        # The nightly check of learned patterns, a sliver of every user's memories.
        Index(
            "ix_memories_live_patterns",
            "user_id",
            postgresql_where=text("is_forgotten IS FALSE AND relation_type = 'derives'"),
        ),
        # A memory is superseded once: a second writer's child would fork its chain.
        Index(
            "uq_memories_parent",
            "parent_id",
            unique=True,
            postgresql_where=text("parent_id IS NOT NULL"),
        ),
        one_of("kind", members(MemoryKind)),
        one_of("shelf_life", members(MemoryShelfLife)),
        one_of("relation_type", members(MemoryRelationType)),
        one_of("source_type", members(MemorySourceType)),
    )


class MemoryEmbedding(Base):
    """One memory's embedding under one model, searched with pgvector.

    Keyed by model so the fast lane's hosted vectors and self-host's local ones
    sit side by side, and a model change fills in beside the vectors in use.
    Liveness is read from memories at query time, never copied here.
    """

    __tablename__ = "memory_embeddings"
    timeline = NotRecorded("part of how memories are found; the memory itself is recorded")

    memory_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    model: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="CASCADE"), nullable=False
    )
    embedding: Mapped[list[float]] = mapped_column(vector(), nullable=False)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owned_reference("memory_id", "memories", OnDelete.CASCADE),
        Index("ix_memory_embeddings_user_model", "user_id", "model"),
    )


# One HNSW index per model: pgvector indexes only fixed-dimension vectors, so each casts
# to its model's size and covers only that model's rows.
for _model in EMBEDDING_MODELS.values():
    _label = f"embedding_{_model.dims}"
    Index(
        f"ix_memory_embeddings_hnsw_{re.sub(r'[^a-z0-9]+', '_', _model.name.lower())}"[:63],
        cast(MemoryEmbedding.embedding, Vector(_model.dims)).label(_label),
        postgresql_using="hnsw",
        postgresql_ops={_label: "vector_cosine_ops"},
        postgresql_where=MemoryEmbedding.model == _model.name,
    )


class MemoryEntity(Base):
    """A named entity (person, place, project, ...) mentioned in memories."""

    __tablename__ = "memory_entities"
    timeline = NotRecorded("part of how memories are found; the memory itself is recorded")

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text(UUID_DEFAULT)
    )
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    # Lowercase-normalized copy of name, maintained at write time, so the
    # uniqueness constraint is case-insensitive ("Nadia" == "nadia").
    name_lower: Mapped[str] = mapped_column(Text, nullable=False)
    entity_type: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = created_at_column()

    __table_args__ = (
        owner_key(),
        UniqueConstraint("user_id", "name_lower", name="uq_memory_entities_user_name"),
        one_of("entity_type", members(MemoryEntityType)),
    )


class MemoryEntityLink(Base):
    """Links a memory to an entity it mentions (event-centric graph)."""

    __tablename__ = "memory_entity_links"
    timeline = NotRecorded("part of how memories are found; the memory itself is recorded")

    memory_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(_MEMORY_ID_FK, ondelete="CASCADE"), primary_key=True
    )
    entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("memory_entities.id", ondelete="CASCADE"),
        primary_key=True,
        # Entity lookups (recall by entity, mention counts) filter on entity_id alone,
        # which the (memory_id, entity_id) key cannot serve.
        index=True,
    )


class MemoryEvidence(Base):
    """The memories a learned pattern was concluded from."""

    __tablename__ = "memory_evidence"
    timeline = NotRecorded("part of how memories are found; the memory itself is recorded")

    pattern_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[str] = user_id_column()

    __table_args__ = (
        owned_reference("pattern_id", "memories", OnDelete.CASCADE),
        owned_reference("source_id", "memories", OnDelete.CASCADE),
        Index("ix_memory_evidence_pattern_id_user_id", "pattern_id", "user_id"),
        Index("ix_memory_evidence_source_id_user_id", "source_id", "user_id"),
        Index("ix_memory_evidence_user_id", "user_id"),
    )


class MemoryGraphEdge(Base):
    """LLM-extracted entity-to-entity relationship with provenance."""

    __tablename__ = "memory_graph_edges"
    timeline = NotRecorded("part of how memories are found; the memory itself is recorded")

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text(UUID_DEFAULT)
    )
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="CASCADE"), nullable=False
    )
    source_entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    target_entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    relationship: Mapped[str] = mapped_column(Text, nullable=False)
    memory_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = created_at_column()

    __table_args__ = (
        # Behind the foreign keys: deleting an entity finds its edges without a scan.
        Index("ix_memory_graph_edges_source_entity_id", "source_entity_id"),
        Index("ix_memory_graph_edges_target_entity_id", "target_entity_id"),
        owned_reference("memory_id", "memories", OnDelete.SET_NULL),
        owned_reference("target_entity_id", "memory_entities", OnDelete.CASCADE),
        owned_reference("source_entity_id", "memory_entities", OnDelete.CASCADE),
        UniqueConstraint(
            "user_id",
            "source_entity_id",
            "relationship",
            "target_entity_id",
            name="uq_memory_graph_edges_triple",
        ),
    )


class MemoryEpisode(Base):
    """One row per (user, date): what happened that day, appended at ingestion."""

    __tablename__ = "memory_episodes"
    timeline = NotRecorded("part of how memories are found; the memory itself is recorded")

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text(UUID_DEFAULT)
    )
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="CASCADE"), nullable=False
    )
    date: Mapped[date] = mapped_column(Date, nullable=False)
    entries: Mapped[list["MemoryEpisodeEntry"]] = typing.cast(
        'Mapped[list["MemoryEpisodeEntry"]]',
        relationship(order_by="MemoryEpisodeEntry.id", lazy="selectin", viewonly=True),
    )
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owner_key(),
        UniqueConstraint("user_id", "date", name="uq_memory_episodes_user_date"),
    )


class MemoryEpisodeEntry(Base):
    """One journal line of a day: when, what and from where; its id is the ingestion order."""

    __tablename__ = "memory_episode_entries"
    timeline = NotRecorded("part of how memories are found; the memory itself is recorded")

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    episode_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="CASCADE"), nullable=False
    )
    time: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    text: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default="")

    __table_args__ = (
        owned_reference("episode_id", "memory_episodes", OnDelete.CASCADE),
        Index("ix_memory_episode_entries_episode", "episode_id", "id"),
        Index("ix_memory_episode_entries_user_id", "user_id"),
    )


class MemoryEpisodeEmbedding(Base):
    """One day's episode summary embedded under one model."""

    __tablename__ = "memory_episode_embeddings"
    timeline = NotRecorded("part of how memories are found; the memory itself is recorded")

    episode_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    model: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="CASCADE"), nullable=False
    )
    embedding: Mapped[list[float]] = mapped_column(vector(), nullable=False)
    created_at: Mapped[datetime] = created_at_column()

    __table_args__ = (
        owned_reference("episode_id", "memory_episodes", OnDelete.CASCADE),
        Index("ix_memory_episode_embeddings_user_model", "user_id", "model"),
    )


class MemoryChat(Base):
    """How far a conversation's log is indexed for search, and up to where the user had it forgotten."""

    __tablename__ = "memory_chats"
    timeline = NotRecorded("part of how memories are found; the memory itself is recorded")

    conversation_id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="CASCADE"), primary_key=True
    )
    #: The embedding model indexed_through holds for; under any other, nothing is indexed yet.
    model: Mapped[str | None] = mapped_column(Text)
    indexed_through: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    #: Entries up to here are never indexed again: the user asked GAIA to forget them.
    forgotten_through: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owned_reference(
            "conversation_id", "conversations", OnDelete.CASCADE, parent_key="conversation_id"
        ),
        not_blank("model"),
        Index("ix_memory_chats_user_id", "user_id"),
    )


class MemoryForgottenExchange(Base):
    """An exchange the user had forgotten, named by the log entry that opens it; never indexed again."""

    __tablename__ = "memory_forgotten_exchanges"
    timeline = NotRecorded("part of how memories are found; the memory itself is recorded")

    conversation_id: Mapped[str] = mapped_column(Text, primary_key=True)
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="CASCADE"), nullable=False
    )

    __table_args__ = (
        owned_reference(
            "conversation_id", "conversations", OnDelete.CASCADE, parent_key="conversation_id"
        ),
        Index("ix_memory_forgotten_exchanges_user", "user_id", "conversation_id"),
    )


class MemoryPassage(Base):
    """A stretch of a conversation's log, embedded under one model; rebuilt from the log at any time."""

    __tablename__ = "memory_passages"
    timeline = NotRecorded("part of how memories are found; the memory itself is recorded")

    conversation_id: Mapped[str] = mapped_column(Text, primary_key=True)
    #: The log entry that opens the exchange it is cut from.
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    part: Mapped[int] = mapped_column(Integer, primary_key=True)
    model: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    #: The user's local day, and the time on their clock as HH:MM.
    date: Mapped[date] = mapped_column(Date, nullable=False)
    time: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    #: The user's own words only: what GAIA said would match every topic it ever explained.
    said_tsv: Mapped[Any] = mapped_column(
        TSVECTOR, Computed(_SAID_TSV, persisted=True), nullable=True
    )
    embedding: Mapped[list[float]] = mapped_column(half_vector(), nullable=False)

    __table_args__ = (
        owned_reference(
            "conversation_id", "conversations", OnDelete.CASCADE, parent_key="conversation_id"
        ),
        one_of("kind", members(PassageKind)),
        Index("ix_memory_passages_user_model", "user_id", "model"),
        Index("ix_memory_passages_user_conversation", "user_id", "conversation_id"),
        Index("ix_memory_passages_said_tsv", "said_tsv", postgresql_using="gin"),
    )


class MemoryDocument(Base):
    """Core markdown document GAIA maintains about the user (user.md, agenda.md, ...)."""

    __tablename__ = "memory_documents"
    timeline = NotRecorded("part of how memories are found; the memory itself is recorded")

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text(UUID_DEFAULT)
    )
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="CASCADE"), nullable=False
    )
    doc_type: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        UniqueConstraint("user_id", "doc_type", name="uq_memory_documents_user_doc"),
        one_of("doc_type", members(MemoryDocType)),
    )
