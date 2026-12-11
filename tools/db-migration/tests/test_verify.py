"""Verify compares a source document with what Postgres stored for it."""

from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import cast

from bson import ObjectId, Timestamp
from gaia_db_migration.drift import DriftWindow
from gaia_db_migration.fidelity import canonical
from gaia_db_migration.pipeline import Prepared
from gaia_db_migration.references import KeyIndex
from gaia_db_migration.source import RawDocument
from gaia_db_migration.spec import CollectionSpec, Moved
from gaia_db_migration.verify import (
    CountCheck,
    SpecResult,
    Verdict,
    constraints_left_not_valid,
    differing_paths,
    stray_lines,
    verify_spec,
)
from pymongo.database import Database
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db.schema_migrations import NotValidConstraint


def test_a_nul_stored_as_its_stand_in_is_no_difference() -> None:
    source = {"output": ["PK\x00\x03 zip"]}
    stored = {"output": ["PK�\x03 zip"]}

    assert list(differing_paths(source, stored)) == []


def test_a_changed_string_beside_a_nul_is_still_a_difference() -> None:
    source = {"output": "PK\x00\x03 zip"}
    stored = {"output": "PK�\x03 tar"}

    assert list(differing_paths(source, stored)) == ["output"]


class _Connection:
    def __init__(self, found: list[NotValidConstraint]) -> None:
        self.found = found

    async def run_sync(self, _fn: object) -> list[NotValidConstraint]:
        return self.found


async def test_a_constraint_left_not_valid_is_named() -> None:
    verdict = Verdict()
    left = NotValidConstraint("todos", "todos_user_id_fkey", "ALTER TABLE todos VALIDATE …")

    await constraints_left_not_valid(cast(AsyncConnection, _Connection([left])), verdict)

    assert verdict.not_valid == ["todos.todos_user_id_fkey: NOT VALID"]


READ_AT = datetime(2026, 12, 10, 17, 0, tzinfo=UTC)
WINDOW = DriftWindow.since(Timestamp(int(READ_AT.timestamp()), 7))
OLD_ID = ObjectId.from_datetime(READ_AT - timedelta(days=30))
NEW_ID = ObjectId.from_datetime(READ_AT + timedelta(minutes=3))
GONE = "in the target, gone from the source"


class _Collection:
    def __init__(self, documents: list[RawDocument]) -> None:
        self.documents = documents

    def find(self, *_args: object, **_kwargs: object) -> "_Collection":
        return self

    def sort(self, *_args: object) -> Iterator[RawDocument]:
        return iter(self.documents)


def _todos(target: Mapping[str, object]) -> Prepared:
    async def read_back(keys: Sequence[str]) -> Mapping[str, object]:
        return {key: target[key] for key in keys if key in target}

    spec = CollectionSpec(
        collection="todos",
        tables=("todos",),
        normalisers=(),
        references=(),
        move=lambda _doc: Moved(key="", rows={}),
        expect=lambda doc: (str(doc["_id"]), canonical({"title": doc["title"]})),
        read_back=read_back,
        key_column="id",
    )
    return Prepared(spec=spec, normalisers=(), keep=None)


async def _verified(document: RawDocument, target: Mapping[str, object]) -> SpecResult:
    source = cast(Database[RawDocument], {"todos": _Collection([document])})
    return await verify_spec(source, _todos(target), KeyIndex(), set(), WINDOW)


async def test_a_row_prod_updated_after_the_catchup_read_is_drift() -> None:
    renamed = {"_id": OLD_ID, "title": "renamed", "updated_at": READ_AT + timedelta(minutes=4)}

    result = await _verified(renamed, {str(OLD_ID): canonical({"title": "draft"})})

    assert result.differences == []
    assert result.drift == [f"todos {OLD_ID}: title differs"]


async def test_a_row_prod_created_after_the_catchup_read_is_drift_when_missing() -> None:
    result = await _verified({"_id": NEW_ID, "title": "new"}, {})

    assert result.differences == []
    assert result.drift == [f"todos {NEW_ID}: missing from the target"]


async def test_a_mismatch_on_a_row_older_than_the_catchup_read_still_fails() -> None:
    stale = {"_id": OLD_ID, "title": "renamed", "updated_at": READ_AT - timedelta(hours=1)}

    result = await _verified(stale, {str(OLD_ID): canonical({"title": "draft"})})

    assert result.differences == [f"todos {OLD_ID}: title differs"]
    assert result.drift == []


async def test_a_change_within_the_read_second_is_not_drift() -> None:
    within = {
        "_id": OLD_ID,
        "title": "renamed",
        "updated_at": READ_AT + timedelta(milliseconds=500),
    }

    result = await _verified(within, {str(OLD_ID): canonical({"title": "draft"})})

    assert result.differences == [f"todos {OLD_ID}: title differs"]


def test_a_target_row_whose_source_is_gone_is_drift_only_when_it_postdates_the_read() -> None:
    fresh = {"id": str(NEW_ID), "updated_at": READ_AT + timedelta(minutes=3)}
    old = {"id": str(OLD_ID), "updated_at": READ_AT - timedelta(days=1)}

    failures, drift = stray_lines("todos", "id", [fresh, old], WINDOW)

    assert drift == [f"todos {NEW_ID}: {GONE}"]
    assert failures == [f"todos {OLD_ID}: {GONE}"]


def test_a_count_off_only_by_drift_rows_is_drift() -> None:
    explained = CountCheck("todos", held=5, moved=6, missing=2, missing_drift=2, strays=1)

    assert explained.is_drift(stray_failures=0)
    assert not explained.is_drift(stray_failures=1)


def test_a_count_off_by_a_row_the_source_still_holds_is_a_failure() -> None:
    one_missing_unexplained = CountCheck(
        "todos", held=5, moved=6, missing=2, missing_drift=1, strays=1
    )
    unidentified_extra = CountCheck("todos", held=7, moved=6, missing=0, missing_drift=0, strays=0)

    assert not one_missing_unexplained.is_drift(stray_failures=0)
    assert not unidentified_extra.is_drift(stray_failures=0)


def test_a_row_stamped_by_its_camel_case_or_last_seen_field_after_the_read_is_drift() -> None:
    after = READ_AT + timedelta(minutes=2)

    assert WINDOW.wrote({"_id": OLD_ID, "updatedAt": after})
    assert WINDOW.wrote({"_id": OLD_ID, "last_seen": after})
    assert not WINDOW.wrote({"_id": OLD_ID, "updatedAt": READ_AT - timedelta(hours=2)})


def test_a_row_the_source_expired_by_its_ttl_after_the_read_is_drift() -> None:
    ttl = {"created_at": timedelta(days=90)}
    expired_after = {"id": "n1", "created_at": READ_AT - timedelta(days=90, minutes=-5)}
    expired_before = {"id": "n2", "created_at": READ_AT - timedelta(days=91)}

    failures, drift = stray_lines(
        "notifications", "id", [expired_after, expired_before], WINDOW, ttl
    )

    assert drift == [f"notifications n1: {GONE}"]
    assert failures == [f"notifications n2: {GONE}"]
