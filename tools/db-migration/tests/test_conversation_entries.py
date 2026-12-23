from datetime import UTC, datetime
from typing import cast

from bson import ObjectId
from gaia_db_migration.mapping.conversations import ENTRY_SPEC, head_back
from gaia_db_migration.spec import Quarantined
import pytest
from sqlalchemy.engine import RowMapping
from tests.unit.services.conversation import log_helpers


def _stored(entry: dict[str, object] | None = None, **extra: object) -> dict[str, object]:
    return {
        **(entry or log_helpers.opened("e-reply").model_dump(mode="json")),
        "_id": ObjectId(),
        "conversation_id": "c-1",
        "user_id": "6a857e12040c9ae55b0b805d",
        "seq": 4,
        "at": datetime(2026, 11, 2, tzinfo=UTC),
        **extra,
    }


@pytest.mark.parametrize("dropped", [True, False])
def test_an_entry_whose_outputs_retention_cleared_keeps_the_marker(dropped: bool) -> None:
    document = _stored(outputs_dropped=dropped)

    (row,) = ENTRY_SPEC.move(document).rows["conversation_entries"]

    assert row["outputs_dropped"] is dropped
    _, expected = ENTRY_SPEC.expect(document)
    _, unmarked = ENTRY_SPEC.expect(_stored(_id=document["_id"], outputs_dropped=not dropped))
    assert expected != unmarked


def test_an_entry_carrying_migration_fields_is_accepted_and_the_field_is_dropped() -> None:
    document = _stored(migration_fields={"text": "renamed"})

    (row,) = ENTRY_SPEC.move(document).rows["conversation_entries"]

    assert "migration_fields" not in row
    _, expected = ENTRY_SPEC.expect(document)
    _, without = ENTRY_SPEC.expect(_stored(_id=document["_id"]))
    assert expected == without


def test_an_entry_the_model_refuses_is_quarantined_naming_the_field() -> None:
    with pytest.raises(Quarantined, match=r"entry\.reply\.surprise: extra_forbidden"):
        ENTRY_SPEC.move(_stored(surprise=1))


@pytest.mark.parametrize(("notified", "delivery"), [(True, "now"), (False, "silent")])
def test_a_run_logged_with_the_legacy_notify_flag_moves_as_its_delivery(
    notified: bool, delivery: str
) -> None:
    fired = log_helpers.fired("e-fired").model_dump(mode="json")
    trigger = {k: v for k, v in fired["run"]["trigger"].items() if k != "workflow_delivery"}
    fired["run"]["trigger"] = {**trigger, "workflow_notify_on_completion": notified}

    (row,) = ENTRY_SPEC.move(_stored(fired)).rows["conversation_entries"]

    run = cast("dict[str, dict[str, object]]", row["body"])["run"]
    assert cast("dict[str, object]", run["trigger"])["workflow_delivery"] == delivery


def test_a_todo_run_logged_with_the_retired_report_form_moves_without_it() -> None:
    woke = log_helpers.todo_woke("e-woke").model_dump(mode="json")
    woke["run"]["report_form"] = "write_up"
    document = _stored(woke)

    (row,) = ENTRY_SPEC.move(document).rows["conversation_entries"]

    assert "report_form" not in cast("dict[str, dict[str, object]]", row["body"])["run"]
    _, expected = ENTRY_SPEC.expect(document)
    _, without = ENTRY_SPEC.expect(
        _stored(log_helpers.todo_woke("e-woke").model_dump(mode="json"), _id=document["_id"])
    )
    assert expected == without


def test_a_head_goes_back_to_mongo_with_created_at_as_the_iso_text_the_previous_build_reads() -> (
    None
):
    created = datetime(2026, 3, 7, 9, 41, 12, 334392, tzinfo=UTC)
    row = {
        "log_head": 3,
        "state": None,
        "runner_epoch": 0,
        "runner_held_epoch": None,
        "workflow_id": None,
    }

    stored = head_back({"conversation_id": "c-1", "createdAt": created}, cast("RowMapping", row))

    assert stored["createdAt"] == "2026-03-07T09:41:12.334392+00:00"
