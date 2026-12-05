from collections.abc import Mapping, Sequence
from datetime import datetime

from gaia_db_migration.load import records, row_problems
from gaia_db_migration.mapping import SPECS
from gaia_db_migration.plan import check_decided, decisions, load_order
from gaia_db_migration.spec import CollectionSpec, KeySet, Moved, OnMissing, Reference
import pytest
from sqlalchemy import null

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
    columns, out = records(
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


def test_records_refuse_a_defaulted_column_only_some_rows_set() -> None:
    with pytest.raises(ValueError, match="default"):
        records(
            "projects",
            [
                {"id": "a" * 24, "user_id": "u", "updated_at": datetime(2026, 1, 1)},
                {"id": "b" * 24, "user_id": "u"},
            ],
        )
