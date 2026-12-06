"""Every Postgres table, one module per domain; metadata is the whole schema Alembic owns."""

from app.db.postgresql import Base
from app.db.tables import (
    automation,
    billing,
    briefings,
    browser_sandbox,
    content,
    conversations,
    identity,
    integrations,
    notifications,
    productivity,
    release,
    rollback_log,
    usage,
    vectors,
)
from app.models import db_oauth, device, memory_db_models

TABLE_MODULES = (
    db_oauth,
    device,
    memory_db_models,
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
