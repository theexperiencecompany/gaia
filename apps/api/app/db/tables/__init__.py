"""Every Postgres table, one module per domain; metadata is the whole schema Alembic owns."""

from app.db.postgresql import Base
from app.db.tables import (
    account_deletions,
    automation,
    billing,
    briefings,
    browser_sandbox,
    connected_apps,
    content,
    conversations,
    deleted_accounts,
    devices,
    identity,
    integrations,
    mail,
    memory,
    notifications,
    oauth,
    outbox,
    product_totals,
    productivity,
    release,
    rollback_log,
    tasks,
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
    tasks,
    briefings,
    billing,
    usage,
    integrations,
    mail,
    content,
    notifications,
    browser_sandbox,
    release,
    outbox,
    account_deletions,
    deleted_accounts,
    product_totals,
    rollback_log,
    vectors,
)
metadata = Base.metadata
apply_schema_rules(Base, metadata)
