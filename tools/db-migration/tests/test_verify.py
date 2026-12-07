"""Verify compares a source document with what Postgres stored for it."""

from gaia_db_migration.verify import differing_paths


def test_a_nul_stored_as_its_stand_in_is_no_difference() -> None:
    source = {"output": ["PK\x00\x03 zip"]}
    stored = {"output": ["PK�\x03 zip"]}

    assert list(differing_paths(source, stored)) == []


def test_a_changed_string_beside_a_nul_is_still_a_difference() -> None:
    source = {"output": "PK\x00\x03 zip"}
    stored = {"output": "PK�\x03 tar"}

    assert list(differing_paths(source, stored)) == ["output"]
