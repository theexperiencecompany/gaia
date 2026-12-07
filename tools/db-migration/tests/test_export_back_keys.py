from collections.abc import Iterator
from uuid import uuid4

from gaia_db_migration import load
from gaia_db_migration.build import mongo_id
from gaia_db_migration.export_back import document_filter, ensure_lookup_index
from gaia_db_migration.source import RawDocument
from pymongo import MongoClient
from pymongo.database import Database
import pytest

OBJECT_ID = "6a857e12040c9ae55b0b805d"
LOCAL_MONGO_URI = "mongodb://localhost:27017"


def test_a_row_that_kept_its_mongo_id_is_matched_by_it() -> None:
    assert load.document_key(load.table("todos")) == ("id",)
    assert document_filter(load.table("todos"), (OBJECT_ID,)) == {"_id": mongo_id(OBJECT_ID)}


def test_a_row_keyed_by_its_own_key_is_matched_by_that_field() -> None:
    assert document_filter(load.table("conversations"), ("c-1",)) == {"conversation_id": "c-1"}


def test_a_key_shared_across_users_is_matched_with_its_owner() -> None:
    """Two users connect gmail: replacing or deleting one record must not touch the other's."""
    table = load.table("user_integrations")

    assert load.document_key(table) == ("user_id", "integration_id")
    assert document_filter(table, (OBJECT_ID, "gmail")) == {
        "user_id": OBJECT_ID,
        "integration_id": "gmail",
    }


@pytest.fixture
def target() -> Iterator[Database[RawDocument]]:
    client: MongoClient[RawDocument] = MongoClient(LOCAL_MONGO_URI)
    name = f"export_back_index_{uuid4().hex[:8]}"
    yield client[name]
    client.drop_database(name)
    client.close()


def test_the_target_gets_an_index_on_the_fields_each_upsert_matches(
    target: Database[RawDocument],
) -> None:
    """Regression: with only _id indexed, every upsert scanned the collection and a full run took hours."""
    collection = target["user_integrations"]

    ensure_lookup_index(collection, load.table("user_integrations"))
    ensure_lookup_index(collection, load.table("user_integrations"))

    keys = [index["key"] for index in collection.index_information().values()]
    assert keys.count([("user_id", 1), ("integration_id", 1)]) == 1


def test_an_index_the_target_already_has_under_another_name_is_reused(
    target: Database[RawDocument],
) -> None:
    collection = target["conversations"]
    collection.create_index([("conversation_id", 1)], name="prod_name")

    ensure_lookup_index(collection, load.table("conversations"))

    assert sorted(collection.index_information()) == ["_id_", "prod_name"]


def test_a_collection_matched_by_id_needs_no_new_index(target: Database[RawDocument]) -> None:
    collection = target["todos"]

    ensure_lookup_index(collection, load.table("todos"))

    assert list(collection.index_information()) == []
