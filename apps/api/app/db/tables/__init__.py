"""Every Postgres table, one module per domain; metadata is the whole schema Alembic owns."""

from app.db.postgresql import Base
from app.db.tables import (
    account_deletions,
    automation,
    billing,
    briefings,
    broadcasts,
    browser_sandbox,
    connected_apps,
    content,
    conversations,
    deleted_accounts,
    devices,
    identity,
    integrations,
    memory,
    notifications,
    oauth,
    outbox,
    product_totals,
    productivity,
    release,
    rollback_log,
    timeline,
    usage,
    vectors,
)
from app.db.tables.schema_rules import apply_schema_rules

TABLE_MODULES = (
    oauth,
    devices,
    connected_apps,
    memory,
    identity,
    conversations,
    productivity,
    automation,
    briefings,
    billing,
    usage,
    integrations,
    content,
    notifications,
    browser_sandbox,
    release,
    outbox,
    account_deletions,
    deleted_accounts,
    broadcasts,
    product_totals,
    rollback_log,
    timeline,
    vectors,
)
metadata = Base.metadata
apply_schema_rules(Base, metadata)
