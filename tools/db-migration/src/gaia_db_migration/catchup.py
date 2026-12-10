"""What the source wrote since a pre-copy began: the instant, and the documents of the big collections.

A catch-up copies every other collection whole again (about a minute), so only the big
collections, which take most of a full copy, are moved by what the change stream names.
"""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
import json
from pathlib import Path

from bson import Timestamp
from pymongo.database import Database

from app.models.conversation_log_models import EntryKind
from gaia_db_migration.source import RawDocument

#: The collections a catch-up moves by document, each with the field its row's key is: every
#: other collection is copied whole again. An entry also has an id field that is not its key.
ROW_KEY_SOURCE: Mapping[str, str] = {
    "conversation_entries": "_id",
    "llm_calls": "_id",
    "workflow_executions": "execution_id",
}
INCREMENTAL = tuple(ROW_KEY_SOURCE)
#: Events after which the change stream no longer names every document that changed.
ENDING_EVENTS = frozenset({"drop", "rename", "dropDatabase", "invalidate"})
AWAIT_MS = 2000


class SourceRewrittenError(RuntimeError):
    """A watched collection was dropped or renamed since the pre-copy: copy it whole instead."""


@dataclass(frozen=True)
class Delta:
    """The _ids of each incremental collection's documents written since the pre-copy."""

    changed: Mapping[str, frozenset[object]]


def source_instant(source: Database[RawDocument]) -> Timestamp:
    """Return the source's current operation time, which a pre-copy records before it reads.

    The driver strips operationTime from command replies, and a ping is no read, so a read in a
    session gives it.
    """
    with source.client.start_session() as session:
        source[INCREMENTAL[0]].find_one({}, {"_id": 1}, session=session)
        instant = session.operation_time
    if instant is None:
        raise RuntimeError("the source gave no operation time; it must be a replica set")
    return instant


def write_since(path: Path, instant: Timestamp) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"time": instant.time, "inc": instant.inc}))


def read_since(path: Path) -> Timestamp:
    recorded = json.loads(path.read_text())
    return Timestamp(int(recorded["time"]), int(recorded["inc"]))


def changed_since(source: Database[RawDocument], since: Timestamp) -> Delta:
    """Read the change stream from since until it has nothing more; a write freeze makes that the end."""
    watched = {"ns.coll": {"$in": list(INCREMENTAL)}}
    ending = {"operationType": {"$in": sorted(ENDING_EVENTS)}}
    changed: dict[str, set[object]] = defaultdict(set)
    with source.watch(
        [{"$match": {"$or": [watched, ending]}}],
        start_at_operation_time=since,
        max_await_time_ms=AWAIT_MS,
    ) as stream:
        while (event := stream.try_next()) is not None:
            if event["operationType"] in ENDING_EVENTS:
                raise SourceRewrittenError(
                    f"{event['operationType']} on {event.get('ns')} since the pre-copy"
                )
            changed[event["ns"]["coll"]].add(event["documentKey"]["_id"])
    return Delta({name: frozenset(changed[name]) for name in INCREMENTAL})


def with_replayed_runs(source: Database[RawDocument], delta: Delta) -> Delta:
    """Add the runs a changed replayed workflow_fired entry names: their run_mode reads it."""
    fires = source["conversation_entries"].find(
        {
            "_id": {"$in": list(delta.changed["conversation_entries"])},
            "kind": EntryKind.WORKFLOW_FIRED.value,
            "replayed": True,
        },
        {"run.execution_id": 1},
    )
    named = sorted({str(fire["run"]["execution_id"]) for fire in fires})
    runs = source["workflow_executions"].find({"execution_id": {"$in": named}}, {"_id": 1})
    replayed = frozenset(run["_id"] for run in runs)
    return Delta(
        {**delta.changed, "workflow_executions": delta.changed["workflow_executions"] | replayed}
    )
