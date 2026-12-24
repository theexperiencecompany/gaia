"""Search past chats through an index built from the conversation log.

memory_conversation_chunks was pushed to by each turn, so a chat it missed was lost to search and
every closed agenda item emptied one. The release step after this one builds memory_passages from
the log. The old table stays: the version still serving reads it until this one takes over.

A user could have had something forgotten, which the log does not know. Those stretches are marked
here, before anything is read: a chat a user-forgotten memory came from, and the chats older
than everything memory still holds of a user it was already learning from, who may have wiped it.

Revision ID: 0029_chat_index
Revises: 0028_memory_evidence
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op
from pgvector.sqlalchemy import HALFVEC
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from app.db.tables.touch import touch_trigger

revision: str = "0029_chat_index"
down_revision: str | Sequence[str] | None = "0028_memory_evidence"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Reasons the engine itself retires a memory for; any other was the user's.
_FORGOTTEN_BY_THE_USER = r"""
INSERT INTO memory_chats (conversation_id, user_id, forgotten_through)
SELECT c.conversation_id, c.user_id, c.log_head
FROM conversations c
WHERE c.log_head > 0 AND EXISTS (
    SELECT 1 FROM memories m
    WHERE m.source_conversation_id = c.conversation_id AND m.user_id = c.user_id
      AND m.is_forgotten
      AND coalesce(m.forget_reason, '') NOT IN ('expired', 'duplicate')
      AND coalesce(m.forget_reason, '') NOT LIKE ALL (
          ARRAY['agenda item resolved:%', 'superseded by%', 'stale state snapshot%']
      )
)
"""

#: Memory went live on 2026-06-15: a user with a chat since then, and nothing learned until
#: a day or more after it, may have cleared what was.
_PERHAPS_WIPED = """
WITH known AS (
    SELECT user_id, min(at) AS since FROM (
        SELECT user_id, created_at AS at FROM memories
        UNION ALL SELECT user_id, created_at FROM memory_conversation_chunks
        UNION ALL SELECT user_id, date::timestamptz FROM memory_episodes
    ) AS kept GROUP BY user_id
), chats AS (
    SELECT c.conversation_id, c.user_id, c.log_head, coalesce(k.since, 'infinity') AS since,
           (SELECT max(e.at) FROM conversation_entries e
            WHERE e.conversation_id = c.conversation_id AND e.user_id = c.user_id
              AND e.kind = 'user_message') AS last_said
    FROM conversations c LEFT JOIN known k USING (user_id)
    WHERE c.log_head > 0
)
INSERT INTO memory_chats (conversation_id, user_id, forgotten_through)
SELECT conversation_id, user_id, log_head FROM chats
WHERE last_said < since - interval '1 day' AND user_id IN (
    SELECT user_id FROM chats
    WHERE last_said >= '2026-06-15' AND last_said < since - interval '1 day'
)
ON CONFLICT DO NOTHING
"""


def upgrade() -> None:
    op.create_table(
        "memory_chats",
        sa.Column("conversation_id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("indexed_through", sa.Integer(), server_default="0", nullable=False),
        sa.Column("forgotten_through", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["conversations.conversation_id", "conversations.user_id"],
            name=op.f("memory_chats_conversation_id_user_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("memory_chats_user_id_fkey"), ondelete="CASCADE"
        ),
        sa.CheckConstraint("model <> ''", name=op.f("memory_chats_model_nonblank_check")),
        sa.PrimaryKeyConstraint("conversation_id", "user_id", name=op.f("memory_chats_pkey")),
        comment="How far a conversation's log is indexed for search, and up to where the user had it forgotten.",
    )
    op.create_index("ix_memory_chats_user_id", "memory_chats", ["user_id"], unique=False)
    op.execute(touch_trigger("memory_chats"))
    op.create_table(
        "memory_passages",
        sa.Column("conversation_id", sa.Text(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("part", sa.Integer(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("time", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "said_tsv",
            postgresql.TSVECTOR(),
            sa.Computed(
                "CASE WHEN kind = 'said' THEN to_tsvector('simple', content) END", persisted=True
            ),
            nullable=True,
        ),
        sa.Column("embedding", HALFVEC(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('exchange', 'said', 'sentence')", name=op.f("memory_passages_kind_check")
        ),
        sa.CheckConstraint("model <> ''", name=op.f("memory_passages_model_nonblank_check")),
        sa.ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["conversations.conversation_id", "conversations.user_id"],
            name=op.f("memory_passages_conversation_id_user_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("memory_passages_user_id_fkey"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint(
            "conversation_id", "seq", "kind", "part", "model", name=op.f("memory_passages_pkey")
        ),
        comment="A stretch of a conversation's log, embedded under one model; rebuilt from the log at any time.",
    )
    op.create_index("ix_memory_passages_user_model", "memory_passages", ["user_id", "model"])
    op.create_index(
        "ix_memory_passages_user_conversation", "memory_passages", ["user_id", "conversation_id"]
    )
    op.create_index(
        "ix_memory_passages_said_tsv", "memory_passages", ["said_tsv"], postgresql_using="gin"
    )
    op.execute(_FORGOTTEN_BY_THE_USER)
    op.execute(_PERHAPS_WIPED)


def downgrade() -> None:
    op.drop_table("memory_passages")
    op.drop_table("memory_chats")
