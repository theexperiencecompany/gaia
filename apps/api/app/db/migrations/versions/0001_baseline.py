"""Adopt the tables create_all built before Alembic owned the schema.

A database the old startup bootstrap built already holds these tables, possibly from an
older build that lacked a later column or stored naive timestamps: every statement here is
idempotent and brings such a database to exactly what a fresh one gets. That bootstrap's
column backfills and timestamptz promotions end here, as one-time steps.

Revision ID: 0001_baseline
Revises:
Create Date: 2026-12-04
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0001_baseline"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ENUMS: dict[str, tuple[str, ...]] = {
    "devicestatus": ("active", "revoked"),
    "deviceserverstatus": ("connected", "error"),
    "mcpauthtype": ("none", "oauth", "bearer"),
    "mcpcredentialstatus": ("pending", "connected", "error"),
}

# Columns later builds added to tables that already existed; NOT NULL ones carry the
# default the old bootstrap gave existing rows.
_ADDED_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("memories", "shelf_life", "varchar(20) NOT NULL DEFAULT 'durable'"),
    ("bridge_device_mcp_servers", "kind", "varchar(20) NOT NULL DEFAULT 'stdio'"),
    ("bridge_devices", "client", "varchar(20)"),
    ("memory_vectors", "updated_at", "timestamptz NOT NULL DEFAULT now()"),
)

# Columns early builds created as naive timestamps holding UTC wall-clock time.
_TIMESTAMPTZ_COLUMNS: tuple[tuple[str, str], ...] = (
    ("oauth_tokens", "expires_at"),
    ("oauth_tokens", "created_at"),
    ("oauth_tokens", "updated_at"),
    ("mcp_credentials", "token_expires_at"),
    ("mcp_credentials", "connected_at"),
    ("mcp_credentials", "created_at"),
    ("mcp_credentials", "updated_at"),
)


def _enum(name: str) -> postgresql.ENUM:
    return postgresql.ENUM(*_ENUMS[name], name=name, create_type=False)


def _create_enum_types() -> None:
    for name, values in _ENUMS.items():
        labels = ", ".join(f"'{value}'" for value in values)
        op.execute(
            f"DO $$ BEGIN CREATE TYPE {name} AS ENUM ({labels}); "
            "EXCEPTION WHEN duplicate_object THEN NULL; END $$"
        )


def _create_tables() -> None:
    op.create_table(
        "bridge_devices",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("platform", sa.String(length=60), nullable=True),
        sa.Column("daemon_version", sa.String(length=40), nullable=True),
        sa.Column("client", sa.String(length=20), nullable=True),
        sa.Column("status", _enum("devicestatus"), nullable=False),
        sa.Column("refresh_token_hash", sa.String(length=64), nullable=False),
        sa.Column("previous_refresh_token_hash", sa.String(length=64), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="bridge_devices_pkey"),
        if_not_exists=True,
    )
    op.create_table(
        "mcp_credentials",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("integration_id", sa.String(length=100), nullable=False),
        sa.Column("auth_type", _enum("mcpauthtype"), nullable=False),
        sa.Column("status", _enum("mcpcredentialstatus"), nullable=False),
        sa.Column("access_token", sa.Text(), nullable=True),
        sa.Column("refresh_token", sa.Text(), nullable=True),
        sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("client_registration", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="mcp_credentials_pkey"),
        sa.UniqueConstraint("user_id", "integration_id", name="uq_mcp_creds_user_integration"),
        if_not_exists=True,
    )
    op.create_table(
        "memories",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("shelf_life", sa.String(length=20), server_default="durable", nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("category_path", sa.String(length=255), nullable=False),
        sa.Column("occurred_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("occurred_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("mentioned_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("is_latest", sa.Boolean(), nullable=False),
        sa.Column("parent_id", sa.UUID(), nullable=True),
        sa.Column("root_id", sa.UUID(), nullable=True),
        sa.Column("relation_type", sa.String(length=20), nullable=True),
        sa.Column("is_forgotten", sa.Boolean(), nullable=False),
        sa.Column("forget_after", sa.DateTime(timezone=True), nullable=True),
        sa.Column("forget_reason", sa.String(length=200), nullable=True),
        sa.Column("source_type", sa.String(length=20), nullable=False),
        sa.Column("source_id", sa.String(), nullable=True),
        sa.Column("importance", sa.Float(), nullable=False),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "search_tsv",
            postgresql.TSVECTOR(),
            sa.Computed(
                "setweight(to_tsvector('english', content), 'A') || "
                "setweight(to_tsvector('english', replace(category_path, '/', ' ')), 'B')",
                persisted=True,
            ),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="memories_pkey"),
        if_not_exists=True,
    )
    op.create_table(
        "memory_documents",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("doc_type", sa.String(length=20), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("history", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="memory_documents_pkey"),
        sa.UniqueConstraint("user_id", "doc_type", name="uq_memory_documents_user_doc"),
        if_not_exists=True,
    )
    op.create_table(
        "memory_entities",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("name_lower", sa.String(length=255), nullable=False),
        sa.Column("entity_type", sa.String(length=50), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="memory_entities_pkey"),
        sa.UniqueConstraint("user_id", "name_lower", name="uq_memory_entities_user_name"),
        if_not_exists=True,
    )
    op.create_table(
        "memory_episodes",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("entries", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="memory_episodes_pkey"),
        sa.UniqueConstraint("user_id", "date", name="uq_memory_episodes_user_date"),
        if_not_exists=True,
    )
    op.create_table(
        "oauth_tokens",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("access_token", sa.Text(), nullable=False),
        sa.Column("refresh_token", sa.Text(), nullable=True),
        sa.Column("token_data", sa.Text(), nullable=False, comment="JSON serialized token data"),
        sa.Column("scopes", sa.Text(), nullable=True, comment="Space-separated OAuth scopes"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="oauth_tokens_pkey"),
        if_not_exists=True,
    )
    op.create_table(
        "bridge_device_mcp_servers",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("device_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("integration_id", sa.String(length=100), nullable=False),
        sa.Column("server_key", sa.String(length=120), nullable=False),
        sa.Column("display_name", sa.String(length=120), nullable=False),
        sa.Column("kind", sa.String(length=20), server_default="stdio", nullable=False),
        sa.Column("status", _enum("deviceserverstatus"), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("tools_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["bridge_devices.id"],
            name="bridge_device_mcp_servers_device_id_fkey",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="bridge_device_mcp_servers_pkey"),
        sa.UniqueConstraint("device_id", "server_key", name="uq_device_server_key"),
        if_not_exists=True,
    )
    op.create_table(
        "memory_entity_links",
        sa.Column("memory_id", sa.UUID(), nullable=False),
        sa.Column("entity_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["entity_id"],
            ["memory_entities.id"],
            name="memory_entity_links_entity_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["memory_id"],
            ["memories.id"],
            name="memory_entity_links_memory_id_fkey",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("memory_id", "entity_id", name="memory_entity_links_pkey"),
        if_not_exists=True,
    )
    op.create_table(
        "memory_graph_edges",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("source_entity_id", sa.UUID(), nullable=False),
        sa.Column("target_entity_id", sa.UUID(), nullable=False),
        sa.Column("relationship", sa.String(length=255), nullable=False),
        sa.Column("memory_id", sa.UUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["memory_id"],
            ["memories.id"],
            name="memory_graph_edges_memory_id_fkey",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["source_entity_id"],
            ["memory_entities.id"],
            name="memory_graph_edges_source_entity_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["target_entity_id"],
            ["memory_entities.id"],
            name="memory_graph_edges_target_entity_id_fkey",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="memory_graph_edges_pkey"),
        sa.UniqueConstraint(
            "user_id",
            "source_entity_id",
            "relationship",
            "target_entity_id",
            name="uq_memory_graph_edges_triple",
        ),
        if_not_exists=True,
    )
    op.create_table(
        "memory_vectors",
        sa.Column("memory_id", sa.UUID(), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("vector", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["memory_id"],
            ["memories.id"],
            name="memory_vectors_memory_id_fkey",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("memory_id", "model", name="memory_vectors_pkey"),
        if_not_exists=True,
    )


_INDEXES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("ix_bridge_devices_previous_refresh_token_hash", "bridge_devices", ("previous_refresh_token_hash",)),
    ("ix_bridge_devices_refresh_token_hash", "bridge_devices", ("refresh_token_hash",)),
    ("ix_bridge_devices_user_id", "bridge_devices", ("user_id",)),
    ("ix_mcp_credentials_user_id", "mcp_credentials", ("user_id",)),
    ("ix_memories_category_path", "memories", ("category_path",)),
    ("ix_memories_user_category", "memories", ("user_id", "category_path")),
    ("ix_memories_user_created", "memories", ("user_id", "created_at")),
    ("ix_memories_user_id", "memories", ("user_id",)),
    ("ix_memories_user_latest", "memories", ("user_id", "is_latest")),
    ("ix_memory_documents_user_id", "memory_documents", ("user_id",)),
    ("ix_memory_entities_user_id", "memory_entities", ("user_id",)),
    ("ix_memory_episodes_user_id", "memory_episodes", ("user_id",)),
    ("ix_oauth_tokens_user_id", "oauth_tokens", ("user_id",)),
    ("ix_bridge_device_mcp_servers_device_id", "bridge_device_mcp_servers", ("device_id",)),
    (
        "ix_bridge_device_mcp_servers_integration_id",
        "bridge_device_mcp_servers",
        ("integration_id",),
    ),
    ("ix_bridge_device_mcp_servers_user_id", "bridge_device_mcp_servers", ("user_id",)),
    ("ix_memory_graph_edges_user_id", "memory_graph_edges", ("user_id",)),
    ("ix_memory_vectors_user_model", "memory_vectors", ("user_id", "model")),
)


def _create_indexes() -> None:
    for name, table, columns in _INDEXES:
        op.create_index(name, table, list(columns), if_not_exists=True)
    op.create_index(
        "ix_memories_search_tsv",
        "memories",
        ["search_tsv"],
        postgresql_using="gin",
        if_not_exists=True,
    )


def _adopt_legacy_columns() -> None:
    for table, column, definition in _ADDED_COLUMNS:
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {definition}")
    # The model declares no default: the old backfill's DEFAULT only filled existing rows.
    op.execute("ALTER TABLE memory_vectors ALTER COLUMN updated_at DROP DEFAULT")
    for table, column in _TIMESTAMPTZ_COLUMNS:
        op.execute(
            "DO $$ BEGIN "
            "IF (SELECT data_type FROM information_schema.columns "
            f"WHERE table_name = '{table}' AND column_name = '{column}') "
            "= 'timestamp without time zone' THEN "
            f"ALTER TABLE {table} ALTER COLUMN {column} "
            f"TYPE timestamptz USING {column} AT TIME ZONE 'UTC'; "
            "END IF; END $$"
        )


def upgrade() -> None:
    _create_enum_types()
    _create_tables()
    _create_indexes()
    _adopt_legacy_columns()


def downgrade() -> None:
    for table in (
        "memory_vectors",
        "memory_graph_edges",
        "memory_entity_links",
        "bridge_device_mcp_servers",
        "oauth_tokens",
        "memory_episodes",
        "memory_entities",
        "memory_documents",
        "memories",
        "mcp_credentials",
        "bridge_devices",
    ):
        op.drop_table(table)
    for name in _ENUMS:
        op.execute(f"DROP TYPE {name}")
