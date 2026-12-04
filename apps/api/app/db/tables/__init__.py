"""Every Postgres table, one module per domain; metadata is the whole schema Alembic owns."""

from app.db.postgresql import Base
from app.db.tables import identity, rollback_log
from app.models import db_oauth, device, memory_db_models

TABLE_MODULES = (db_oauth, device, memory_db_models, identity, rollback_log)
metadata = Base.metadata
