"""Two promises of account deletion, held by the schema: every row of a user goes, and what is kept names nobody."""

from __future__ import annotations

from sqlalchemy import Boolean, Date

from app.db.tables import metadata
from app.db.tables.billing import SpentApplePurchaseRow
from app.db.tables.columns import closed_sets
from app.db.tables.deleted_accounts import DeletedAccountSummaryRow

#: The rows that outlive the account on purpose, their owner cleared: the payment webhook claims, and
#: what other people use (a published integration, an instance's toolkit, a workflow template).
_OWNER_CLEARED = {
    "processed_webhooks.user_id",
    "integrations.created_by",
    "composio_toolkits.created_by",
    "workflows.created_by",
}
#: Set by code from GAIA's own app catalogue; a CHECK would need a migration per new app.
_CATALOGUE_IDS = "connected_apps"


def test_deleting_a_user_deletes_every_row_that_names_them() -> None:
    users = metadata.tables["users"]
    kept = {
        f"{table.name}.{key.parent.name}"
        for table in metadata.sorted_tables
        for key in table.foreign_keys
        if key.column.table is users and key.ondelete != "CASCADE"
    }
    assert kept == _OWNER_CLEARED


def test_every_owner_column_references_the_users_table() -> None:
    """A user_id with no foreign key is a row erasure cannot reach."""
    users = metadata.tables["users"]
    unreferenced = {
        table.name
        for table in metadata.sorted_tables
        if (owner := table.columns.get("user_id")) is not None
        and not _reaches(owner.table.name, users.name, set())
    }
    # The Mongo rollback log, dropped with Mongo.
    assert unreferenced == {"row_changes"}


def _reaches(table: str, target: str, seen: set[str]) -> bool:
    """Whether deleting from target cascades to table, directly or through its parents."""
    if table == target:
        return True
    if table in seen:
        return False
    seen.add(table)
    return any(
        key.ondelete in ("CASCADE", "SET NULL") and _reaches(key.column.table.name, target, seen)
        for key in metadata.tables[table].foreign_keys
    )


def test_a_deleted_accounts_summary_holds_no_id_and_no_free_text() -> None:
    table = metadata.tables[DeletedAccountSummaryRow.__tablename__]
    closed = {rule.column for rule in closed_sets(table)}
    open_columns = {
        column.name
        for column in table.columns
        if not isinstance(column.type, (Boolean, Date)) and column.name not in closed
    }
    assert open_columns == {"id", _CATALOGUE_IDS}
    assert not table.foreign_keys


def test_what_is_kept_of_an_apple_purchase_is_its_id_and_its_period() -> None:
    table = metadata.tables[SpentApplePurchaseRow.__tablename__]
    assert set(table.columns.keys()) == {"original_transaction_id", "period_start"}
    assert not table.foreign_keys


def test_a_deleted_accounts_dates_are_months() -> None:
    table = metadata.tables[DeletedAccountSummaryRow.__tablename__]
    checks = {str(getattr(rule, "sqltext", "")) for rule in table.constraints}
    dates = [column.name for column in table.columns if isinstance(column.type, Date)]
    assert dates
    for name in dates:
        assert f"extract(day FROM {name}) = 1" in checks
