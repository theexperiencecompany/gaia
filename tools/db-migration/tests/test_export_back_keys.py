from gaia_db_migration import load
from gaia_db_migration.build import mongo_id
from gaia_db_migration.export_back import document_filter

OBJECT_ID = "6a857e12040c9ae55b0b805d"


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
