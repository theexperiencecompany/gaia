"""The trigger each declaration turns into, word for word: the function in Postgres reads these exact keys."""

import json
import re

import pytest
from sqlalchemy import Column, MetaData, Table, Text

from app.constants.timeline import Kind, Result, Why
from app.db.timeline_rules import (
    ANY_VALUE,
    NotRecorded,
    Records,
    RecordsWork,
    TimelineRule,
    Via,
    register_rule,
    timeline_ddl,
)

THING = Records(
    "thing",
    changes=["colour"],
    mentions=["body"],
    schedule=["due"],
    name=Via("list_id", "lists", take="title", key="list_key"),
    id="thing_id",
    owner="owner_id",
    keeps_name=True,
)
ATTEMPT = RecordsWork(
    Kind.WORKFLOW_RAN,
    key=["run_id", "try"],
    state=["ended", "status"],
    results={"": Result.OPEN, "ok": Result.DONE, ANY_VALUE: Result.FAILED},
    may_take_seconds=1800,
    on="thing_id",
    name="facts.title",
    owner=Via("thing_id", "things"),
    reason="end_reason",
    reasons={"slow": Why.TIMED_OUT},
    state_reasons={"": Why.FILTERED_OUT},
    error="error_text",
    started="started_at",
    ended="ended_at",
    due="due_at",
    details=["facts.steps", "count"],
    overruled=("skipped", Result.NOTHING),
    ends_when_deleted=True,
    only=("form", ["run", "test"]),
)


def _parts(rule: TimelineRule) -> tuple[str, dict[str, object]]:
    """Split the DDL into its events and the JSON its function is given."""
    ddl = timeline_ddl("things", rule)
    assert ddl is not None
    found = re.fullmatch(
        r"CREATE TRIGGER timeline AFTER (.*) EXECUTE FUNCTION timeline_record\('(.*)'\)", ddl
    )
    assert found is not None, ddl
    return found.group(1), json.loads(found.group(2).replace("''", "'"))


def test_a_thing_fires_on_what_it_names_and_hands_over_all_it_declares() -> None:
    assert _parts(THING) == (
        "INSERT OR UPDATE OF colour, body, due OR DELETE ON things FOR EACH ROW",
        {
            "form": "change",
            "noun": "thing",
            "id": "thing_id",
            "values": ["colour"],
            "mentions": ["body"],
            "schedule": ["due"],
            "keeps_name": True,
            "owner": {"column": "owner_id"},
            "name": {"column": "list_id", "table": "lists", "take": "title", "key": "list_key"},
        },
    )


def test_an_attempt_fires_on_its_status_and_hands_over_how_to_read_it() -> None:
    assert _parts(ATTEMPT) == (
        "INSERT OR UPDATE OF ended, status, end_reason, error_text, ended_at, skipped, facts, count"
        " OR DELETE ON things FOR EACH ROW WHEN (NEW.form IN ('run', 'test'))",
        {
            "form": "work",
            "what": "workflow.ran",
            "key": ["run_id", "try"],
            "id": "thing_id",
            "state": ["ended", "status"],
            "results": {"": "open", "ok": "done", "*": "failed"},
            "reason": "end_reason",
            "reasons": {"slow": "timed_out"},
            "state_reasons": {"": "filtered_out"},
            "error": "error_text",
            "started": "started_at",
            "ended": "ended_at",
            "due": "due_at",
            "may_take": 1800,
            "values": ["facts.steps", "count"],
            "overruled": ["skipped", "nothing"],
            "owner": {"column": "thing_id", "table": "things", "take": "user_id", "key": "id"},
            "name": {"column": "facts.title"},
        },
    )


def test_what_is_left_out_is_left_out_of_the_trigger_too() -> None:
    assert _parts(Records("thing")) == (
        "INSERT OR DELETE ON things FOR EACH ROW",
        {"form": "change", "noun": "thing", "id": "id", "owner": {"column": "user_id"}},
    )
    assert timeline_ddl("things", NotRecorded("upkeep")) is None


def test_the_ddl_is_the_same_every_time_and_no_colon_reads_as_a_parameter() -> None:
    ddl = timeline_ddl("things", ATTEMPT)
    assert ddl is not None
    assert re.search(r":\w", ddl) is None
    keys = list(_parts(ATTEMPT)[1])
    assert keys == sorted(keys)
    assert timeline_ddl("things", Records("o'clock")) is not None
    assert "o''clock" in str(timeline_ddl("things", Records("o'clock")))


def _table(*columns: str) -> Table:
    return Table("things", MetaData(), *(Column(name, Text) for name in columns))


@pytest.mark.parametrize(
    ("rule", "columns", "missing"),
    [
        (THING, ["thing_id", "owner_id", "colour", "body", "due"], "list_id"),
        (THING, ["list_id"], "body, colour, due, owner_id, thing_id"),
        (
            ATTEMPT,
            ["ended", "status", "end_reason", "error_text", "ended_at", "skipped"],
            "count, due_at, facts, form, run_id, started_at, thing_id, try",
        ),
    ],
)
def test_a_column_a_table_lacks_stops_it_from_loading_by_name(
    rule: TimelineRule, columns: list[str], missing: str
) -> None:
    with pytest.raises(TypeError) as refused:
        register_rule(_table(*columns), rule)
    assert str(refused.value) == f"things.timeline names no such column: {missing}"
