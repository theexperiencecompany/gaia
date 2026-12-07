"""Every Postgres table, one module per domain; metadata is the whole schema Alembic owns."""

from app.db.postgresql import Base
from app.db.tables import (
    automation,
    billing,
    briefings,
    browser_sandbox,
    content,
    conversations,
    devices,
    identity,
    integrations,
    memory,
    notifications,
    oauth,
    productivity,
    release,
    rollback_log,
    usage,
    vectors,
)

TABLE_MODULES = (
    oauth,
    devices,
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
    rollback_log,
    vectors,
)
metadata = Base.metadata
