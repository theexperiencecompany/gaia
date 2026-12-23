from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

from asyncpg.exceptions import NotNullViolationError
from gaia_db_migration.catchup import INCREMENTAL
from gaia_db_migration.fidelity import canonical
from gaia_db_migration.load import (
    kept_tables,
    predating_keys,
    record_groups,
    row_problems,
    settling,
    table,
)
from gaia_db_migration.mapping import SPECS
from gaia_db_migration.plan import check_decided, decisions, load_order, writers_of
from gaia_db_migration.spec import CollectionSpec, KeySet, Moved, OnMissing, Reference
from gaia_db_migration.transfer import DERIVED_TABLES, refusal_reason
import pytest
from sqlalchemy import null
from sqlalchemy.dialects import postgresql

from app.db.postgresql import Base

PARENT = KeySet("parents", ("id",))
CHILD = KeySet("children", ("id",))


async def _nothing(_keys: Sequence[str]) -> Mapping[str, object]:
    return {}


def spec(name: str, *references: Reference) -> CollectionSpec:
    return CollectionSpec(
        collection=name,
        tables=(name,),
        normalisers=(),
        references=references,
        move=lambda _doc: Moved(key="", rows={}),
        expect=lambda _doc: ("", None),
        read_back=_nothing,
        key_columns=("id",),
    )


def test_a_referenced_collection_loads_first() -> None:
    order = load_order(
        [spec("children", Reference(("parent_id",), PARENT, OnMissing.DROP)), spec("parents")]
    )
    assert [s.collection for s in order] == ["parents", "children"]


def test_a_cycle_needs_a_deferred_reference() -> None:
    cyclic = [
        spec("children", Reference(("parent_id",), PARENT, OnMissing.DROP)),
        spec("parents", Reference(("child_id",), CHILD, OnMissing.NULL)),
    ]
    with pytest.raises(ValueError, match="cycle"):
        load_order(cyclic)
    deferred = [
        spec("children", Reference(("parent_id",), PARENT, OnMissing.DROP)),
        spec("parents", Reference(("child_id",), CHILD, OnMissing.NULL, deferred="child_id")),
    ]
    assert [s.collection for s in load_order(deferred)] == ["parents", "children"]


def test_every_spec_loads_in_an_order_with_no_undeferred_cycle() -> None:
    assert len(load_order(list(SPECS))) == len(SPECS)


def test_every_moved_collection_has_a_spec_and_every_spec_a_decision() -> None:
    check_decided(decisions(), SPECS)


def test_an_undecided_source_collection_is_refused() -> None:
    with pytest.raises(RuntimeError, match="no entry"):
        check_decided([*decisions(), "surprise_collection"], SPECS)


def test_a_row_left_null_where_the_table_says_not_null_is_named() -> None:
    problems = row_problems("projects", {"id": "a" * 24, "user_id": None, "name": "n"})
    assert "projects.user_id: NOT NULL, null" in problems


def test_a_timestamp_held_as_text_is_named() -> None:
    problems = row_problems(
        "projects", {"id": "a" * 24, "user_id": "u", "created_at": "2026-01-01"}
    )
    assert "projects.created_at: a timestamp held as str" in problems


def test_records_null_what_an_optional_group_leaves_out_and_encode_json() -> None:
    [(columns, out)] = record_groups(
        "todo_trigger_subscriptions",
        [
            {
                "todo_id": "t",
                "id": "w1",
                "gate": null(),
                "conditions": [],
                "trigger_data": {"a": 1},
            },
            {
                "todo_id": "t",
                "id": "w2",
                "account_id": "acc",
                "gate": {"kind": "x"},
                "conditions": [],
                "trigger_data": {},
            },
        ],
    )
    first, second = (dict(zip(columns, values, strict=True)) for values in out)
    assert first["account_id"] is None
    assert first["gate"] is None
    assert second["gate"] == '{"kind": "x"}'
    assert first["trigger_data"] == '{"a": 1}'


def test_rows_leaving_a_default_out_copy_apart_from_rows_that_set_it() -> None:
    groups = record_groups(
        "projects",
        [
            {"id": "a" * 24, "user_id": "u", "updated_at": datetime(2026, 1, 1)},
            {"id": "b" * 24, "user_id": "u"},
            {"id": "c" * 24, "user_id": "u", "updated_at": datetime(2026, 1, 2)},
        ],
    )
    by_columns = {tuple(columns): [values[0] for values in out] for columns, out in groups}
    assert by_columns == {
        ("id", "updated_at", "user_id"): ["a" * 24, "c" * 24],
        ("id", "user_id"): ["b" * 24],
    }


def test_instants_compare_at_the_millisecond_mongo_keeps() -> None:
    precise = datetime(2026, 1, 1, 0, 0, 0, 123456, tzinfo=UTC)
    assert canonical(precise) == canonical(precise.replace(microsecond=123000))
    assert canonical(precise) != canonical(precise.replace(microsecond=124000))


def test_a_table_a_kept_table_references_is_kept_too() -> None:
    references = [("memories", "conversations"), ("conversations", "todos"), ("todos", "users")]
    owned = {"conversations", "todos", "users", "notes"}
    assert kept_tables(references, owned, derived=()) == {"conversations", "todos", "users"}


def test_every_table_the_transfer_truncates_is_named_only_by_tables_it_truncates() -> None:
    references = [
        (table.name, key.column.table.name)
        for table in Base.metadata.sorted_tables
        for key in table.foreign_keys
    ]
    owned = set(writers_of(SPECS))
    truncated = (owned - kept_tables(references, owned, DERIVED_TABLES)) | set(DERIVED_TABLES)
    blocking = sorted(
        (referencing, referenced)
        for referencing, referenced in references
        if referenced in truncated and referencing not in truncated
    )
    assert blocking == []


def test_no_table_the_transfer_leaves_unowned_keeps_a_child_table() -> None:
    """Regression: todo_watch_repeat_claims, which no collection fills, kept todo_trigger_subscriptions."""
    references = [
        (table.name, key.column.table.name)
        for table in Base.metadata.sorted_tables
        for key in table.foreign_keys
    ]
    owned = set(writers_of(SPECS))
    children = {table for spec in SPECS for table in spec.tables[1:]}
    assert kept_tables(references, owned, DERIVED_TABLES) & children == set()


def test_a_not_null_refusal_names_the_column_it_left_empty() -> None:
    refused = NotNullViolationError("null value in column")
    vars(refused).update(table_name="conversations", column_name="title")
    assert refusal_reason(refused).endswith("NotNullViolationError conversations.title")


def test_every_key_from_a_table_the_copy_keeps_into_one_it_moves_is_settled() -> None:
    """Regression: prod's mcp_credentials named retired integrations and failed validation."""
    owned = set(writers_of(SPECS))
    settled = {
        (key.table.name, key.referred_table.name) for key in predating_keys(owned, DERIVED_TABLES)
    }
    assert {
        ("mcp_credentials", "integrations"),
        ("bridge_device_mcp_servers", "integrations"),
        ("memories", "users"),
        ("memories", "conversations"),
        ("memory_conversation_chunks", "conversations"),
    } <= settled
    assert not {name for name, _ in settled} & (owned | set(DERIVED_TABLES))


def _sql(table_name: str, referred: str) -> str:
    (key,) = [
        key
        for key in table(table_name).foreign_key_constraints
        if key.referred_table.name == referred
    ]
    return str(settling(key).compile(dialect=postgresql.dialect()))


def test_settling_a_cascade_key_deletes_and_a_set_null_key_clears_only_its_named_column() -> None:
    cascade = _sql("mcp_credentials", "integrations")
    set_null = _sql("memories", "conversations")

    assert cascade.startswith("DELETE FROM mcp_credentials")
    assert set_null.startswith("UPDATE memories SET source_conversation_id=")
    assert "user_id=" not in set_null.split("WHERE")[0]
    assert "memories.user_id IS NOT NULL" in set_null


def test_a_catch_up_truncates_only_tables_no_kept_or_incremental_table_names() -> None:
    references = [
        (table.name, key.column.table.name)
        for table in Base.metadata.sorted_tables
        for key in table.foreign_keys
    ]
    owned = set(writers_of([spec for spec in SPECS if spec.name not in INCREMENTAL]))
    truncated = (owned - kept_tables(references, owned, DERIVED_TABLES)) | set(DERIVED_TABLES)
    blocking = sorted(
        (referencing, referenced)
        for referencing, referenced in references
        if referenced in truncated and referencing not in truncated
    )
    assert {spec.tables for spec in SPECS if spec.name in INCREMENTAL} == {
        (name,) for name in INCREMENTAL
    }
    assert blocking == []
