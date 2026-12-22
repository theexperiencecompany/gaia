from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime
import os
from pathlib import Path
import subprocess
import sys
from types import TracebackType
from typing import cast

from bson import ObjectId, Timestamp
from gaia_db_migration import load
from gaia_db_migration.catchup import (
    INCREMENTAL,
    ROW_KEY_SOURCE,
    Delta,
    SourceRewrittenError,
    changed_since,
    with_replayed_runs,
)
from gaia_db_migration.mapping import SPECS
from gaia_db_migration.pipeline import prepare
from gaia_db_migration.quarantine import Entry, Quarantine
from gaia_db_migration.source import RawDocument
from gaia_db_migration.transfer import still_left_behind
from pymongo.database import Database
import pytest
from tests.unit.services.conversation import log_helpers

from app.models.conversation_log_models import EntryKind

SINCE = Timestamp(1_700_000_000, 1)


class _Stream:
    def __init__(self, events: Sequence[Mapping[str, object]]) -> None:
        self.events = list(events)

    def __enter__(self) -> "_Stream":
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        return None

    def try_next(self) -> Mapping[str, object] | None:
        return self.events.pop(0) if self.events else None


class _Collection:
    def __init__(self, documents: Sequence[dict[str, object]]) -> None:
        self.documents = documents
        self.queries: list[dict[str, object]] = []

    def find(self, query: dict[str, object], *_: object, **__: object) -> "_Found":
        self.queries.append(query)
        return _Found([d for d in self.documents if _matches(d, query)])


class _Found:
    def __init__(self, documents: list[dict[str, object]]) -> None:
        self.found = documents

    def sort(self, *_: object) -> "_Found":
        return self

    def __iter__(self) -> Iterator[dict[str, object]]:
        return iter(self.found)


def _matches(document: Mapping[str, object], query: Mapping[str, object]) -> bool:
    for field, wanted in query.items():
        value = document.get(field)
        if isinstance(wanted, Mapping):
            if value not in cast("Mapping[str, list[object]]", wanted)["$in"]:
                return False
        elif value != wanted:
            return False
    return True


class _Source:
    def __init__(
        self,
        events: Sequence[Mapping[str, object]] = (),
        collections: Mapping[str, _Collection] | None = None,
    ) -> None:
        self.events = events
        self.collections = dict(collections or {})
        self.watched_from: object = None

    def watch(self, _pipeline: object, start_at_operation_time: object, **_: object) -> _Stream:
        self.watched_from = start_at_operation_time
        return _Stream(self.events)

    def __getitem__(self, name: str) -> _Collection:
        return self.collections[name]


def _db(source: _Source) -> Database[RawDocument]:
    return cast(Database[RawDocument], source)


def _event(operation: str, collection: str, document_id: object) -> dict[str, object]:
    return {
        "operationType": operation,
        "ns": {"coll": collection},
        "documentKey": {"_id": document_id},
    }


def test_the_change_stream_names_every_document_written_since_the_pre_copy_once() -> None:
    entry, call = ObjectId(), ObjectId()
    source = _Source(
        [
            _event("insert", "conversation_entries", entry),
            _event("update", "conversation_entries", entry),
            _event("delete", "llm_calls", call),
        ]
    )
    delta = changed_since(_db(source), SINCE)
    assert source.watched_from == SINCE
    assert delta.changed == {
        "conversation_entries": frozenset({entry}),
        "llm_calls": frozenset({call}),
        "workflow_executions": frozenset(),
    }


@pytest.mark.parametrize("operation", ["drop", "rename", "invalidate"])
def test_a_watched_collection_rewritten_since_the_pre_copy_refuses_the_catch_up(
    operation: str,
) -> None:
    source = _Source([{"operationType": operation, "ns": {"coll": "llm_calls"}}])
    with pytest.raises(SourceRewrittenError):
        changed_since(_db(source), SINCE)


def test_a_replayed_fire_written_since_brings_the_run_it_names_into_the_catch_up() -> None:
    fire, other_fire, run, untouched_run = ObjectId(), ObjectId(), ObjectId(), ObjectId()
    entries = _Collection(
        [
            {
                "_id": fire,
                "kind": EntryKind.WORKFLOW_FIRED.value,
                "replayed": True,
                "run": {"execution_id": "e1"},
            },
            {
                "_id": other_fire,
                "kind": EntryKind.WORKFLOW_FIRED.value,
                "replayed": True,
                "run": {"execution_id": "e2"},
            },
        ]
    )
    runs = _Collection(
        [{"_id": run, "execution_id": "e1"}, {"_id": untouched_run, "execution_id": "e2"}]
    )
    source = _Source(collections={"conversation_entries": entries, "workflow_executions": runs})
    delta = Delta(
        {name: frozenset() for name in INCREMENTAL} | {"conversation_entries": frozenset({fire})}
    )
    widened = with_replayed_runs(_db(source), delta)
    assert widened.changed["workflow_executions"] == frozenset({run})


def test_a_catch_up_reads_only_the_documents_written_since() -> None:
    (spec,) = [spec for spec in SPECS if spec.name == "llm_calls"]
    kept, written = ObjectId(), ObjectId()
    calls = _Collection([{"_id": kept}, {"_id": written}])
    source = _Source(collections={"llm_calls": calls})
    prepared = prepare(spec, _db(source), only=frozenset({written}))
    assert [document["_id"] for document in prepared.documents(_db(source))] == [written]


def _moved_key(collection: str, document: Mapping[str, object]) -> object:
    (spec,) = [spec for spec in SPECS if spec.collection == collection]
    moved = dict(document)
    for normaliser in spec.normalisers:
        moved = normaliser(moved)
    (row,) = spec.move(moved).rows[spec.tables[0]]
    return row[load.row_key(load.table(spec.tables[0])).name]


def test_each_incremental_row_is_keyed_by_the_field_the_catch_up_compares() -> None:
    entry = {
        **log_helpers.opened("e-reply").model_dump(mode="json"),
        "_id": ObjectId(),
        "conversation_id": "c-1",
        "user_id": "6a857e12040c9ae55b0b805d",
        "seq": 4,
        "at": datetime(2026, 11, 2, tzinfo=UTC),
    }
    call = {
        "_id": ObjectId(),
        "created_at": datetime(2026, 1, 1, tzinfo=UTC),
        "agent_name": "comms_agent",
        "background": False,
        "charge_to_budget": True,
        "model_requested": "m",
        "input_tokens": 10,
        "output_tokens": 5,
        "cost_usd": 0.01,
        "cost_source": "provider",
        "duration_ms": 1234,
    }
    run = {
        "_id": ObjectId(),
        "execution_id": "exec-1",
        "workflow_id": "wf-1",
        "user_id": "6a857e12040c9ae55b0b805d",
        "status": "success",
        "started_at": datetime(2026, 1, 1, tzinfo=UTC),
        "completed_at": datetime(2026, 1, 1, 0, 1, tzinfo=UTC),
        "trigger_type": "manual",
        "run_mode": "agent",
    }
    samples = {"conversation_entries": entry, "llm_calls": call, "workflow_executions": run}
    assert set(samples) == set(ROW_KEY_SOURCE)
    for collection, document in samples.items():
        assert _moved_key(collection, document) == str(document[ROW_KEY_SOURCE[collection]])


def test_a_catch_up_still_reports_the_earlier_quarantines_it_does_not_move_again() -> None:
    left, rewritten, deleted = ObjectId(), ObjectId(), ObjectId()
    earlier = Quarantine(
        [
            Entry("conversation_entries", str(left), "broken"),
            Entry("conversation_entries", str(rewritten), "broken"),
            Entry("llm_calls", str(deleted), "broken"),
            Entry("todos", str(ObjectId()), "re-moved whole, so this run reports it afresh"),
        ]
    )
    delta = Delta(
        {"conversation_entries": frozenset({rewritten}), "llm_calls": frozenset({deleted})}
    )
    incremental = [spec for spec in SPECS if spec.name in delta.changed]

    kept = still_left_behind(earlier, incremental, delta)

    assert kept.entries == [Entry("conversation_entries", str(left), "broken")]


def test_the_native_catch_up_imports_from_any_directory(tmp_path: Path) -> None:
    """Regression: db-catchup-native imported scripts.migrate_schema, which only apps/api's cwd could see."""
    env = {name: value for name, value in os.environ.items() if name != "PYTHONPATH"}
    imported = subprocess.run(
        [sys.executable, "-c", "import gaia_db_migration.native_catchup"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert imported.returncode == 0, imported.stderr[-600:]
