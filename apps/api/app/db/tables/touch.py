"""The one owner of updated_at: a trigger that stamps it on every UPDATE of a table that has it.

An INSERT takes the column's server default. Python never writes updated_at; only SQL that
sets it on purpose (a backfill, a test backdating a row) keeps its own value.
"""

TOUCH_UPDATED_AT = "touch_updated_at"
#: A transaction-local setting a bulk load turns on so every row trigger skips its rows.
SUSPEND_ROW_TRIGGERS = "gaia.suspend_row_triggers"
#: The SQL function every row trigger asks before acting.
ROW_TRIGGERS_SUSPENDED = "row_triggers_suspended"

CREATE_TOUCH_FUNCTIONS: tuple[str, ...] = (
    f"""
CREATE OR REPLACE FUNCTION {ROW_TRIGGERS_SUSPENDED}() RETURNS boolean LANGUAGE sql STABLE SET search_path = '' AS $$
    SELECT coalesce(current_setting('{SUSPEND_ROW_TRIGGERS}', true) = 'on', false)
$$
""",
    f"""
CREATE OR REPLACE FUNCTION {TOUCH_UPDATED_AT}() RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $$
BEGIN
    IF public.{ROW_TRIGGERS_SUSPENDED}() THEN
        RETURN NEW;
    END IF;
    IF NEW.updated_at IS NOT DISTINCT FROM OLD.updated_at THEN
        NEW.updated_at := now();
    END IF;
    RETURN NEW;
END
$$
""",
    f"COMMENT ON FUNCTION {ROW_TRIGGERS_SUSPENDED}() IS "
    "'Whether this transaction set gaia.suspend_row_triggers, so every row trigger skips its rows'",
    "COMMENT ON FUNCTION touch_updated_at() IS "
    "'Stamps updated_at with now() on every UPDATE that did not set it itself'",
)
DROP_TOUCH_FUNCTION = f"DROP FUNCTION {TOUCH_UPDATED_AT}(), {ROW_TRIGGERS_SUSPENDED}()"


def touch_trigger(table: str) -> str:
    """Return the DDL that keeps table.updated_at on every UPDATE; idempotent."""
    return (
        f"CREATE OR REPLACE TRIGGER {TOUCH_UPDATED_AT} BEFORE UPDATE ON {table} "
        f"FOR EACH ROW EXECUTE FUNCTION {TOUCH_UPDATED_AT}()"
    )


def drop_touch_trigger(table: str) -> str:
    """Return the DDL that removes table's updated_at trigger."""
    return f"DROP TRIGGER {TOUCH_UPDATED_AT} ON {table}"
