"""The archive export writes every document exactly, checksums it, and refuses a short file."""

from collections.abc import Iterator
from datetime import datetime
import gzip
import hashlib
import json
from pathlib import Path
import uuid

from bson import ObjectId, json_util
from bson.json_util import CANONICAL_JSON_OPTIONS
from gaia_db_migration.archive import (
    ArchiveMismatchError,
    archive_collections,
    export_archive,
    export_collection,
    verify_file,
)
from gaia_db_migration.source import RawDocument
from pymongo import MongoClient
from pymongo.database import Database
import pytest

LOCAL_MONGO_URI = "mongodb://localhost:27017"
PROTECTED_DATABASES = frozenset({"gaia_snapshot", "GAIA"})


@pytest.fixture
def source_db() -> Iterator[Database[RawDocument]]:
    client: MongoClient[RawDocument] = MongoClient(LOCAL_MONGO_URI)
    name = f"gaia_archive_test_{uuid.uuid4().hex}"
    assert name not in PROTECTED_DATABASES
    yield client[name]
    client.drop_database(name)
    client.close()


def _lines(path: Path) -> list[str]:
    with gzip.open(path, "rt", encoding="utf-8") as archived:
        return archived.read().splitlines()


def test_document_round_trips_exactly(source_db: Database[RawDocument], tmp_path: Path) -> None:
    document: RawDocument = {
        "_id": ObjectId(),
        "created_at": datetime(2026, 4, 5, 12, 30, 1, 123000),
        "nested": {"title": "goal", "steps": [1, {"done": False}]},
        "payload": b"\x00\x01binary\xff",
    }
    source_db["goals"].insert_one(dict(document))

    archived = export_collection(source_db, "goals", tmp_path)

    lines = _lines(tmp_path / archived.file)
    assert archived.documents == 1
    assert len(lines) == 1
    assert json_util.loads(lines[0], json_options=CANONICAL_JSON_OPTIONS) == document


def test_manifest_sha256_matches_the_file(source_db: Database[RawDocument], tmp_path: Path) -> None:
    source_db["mail"].insert_many([{"subject": f"m{index}"} for index in range(3)])

    export_archive(source_db, tmp_path, "r2://bucket/prefix")

    manifest = json.loads((tmp_path / "manifest.json").read_text())
    entry = manifest["collections"]["mail"]
    contents = (tmp_path / entry["file"]).read_bytes()
    assert entry["sha256"] == hashlib.sha256(contents).hexdigest()
    assert entry["bytes"] == len(contents)
    assert entry["documents"] == 3
    assert manifest["source_db"] == source_db.name
    assert manifest["upload_to"] == "r2://bucket/prefix"
    assert sorted(manifest["collections"]) == archive_collections()


def test_empty_collection_yields_an_empty_file(
    source_db: Database[RawDocument], tmp_path: Path
) -> None:
    archived = export_collection(source_db, "feedback", tmp_path)

    assert archived.documents == 0
    assert _lines(tmp_path / archived.file) == []


def test_verify_raises_when_a_line_is_missing(
    source_db: Database[RawDocument], tmp_path: Path
) -> None:
    source_db["waitlist"].insert_many([{"email_hash": str(index)} for index in range(2)])
    archived = export_collection(source_db, "waitlist", tmp_path)
    path = tmp_path / archived.file
    truncated = _lines(path)[:-1]
    with gzip.open(path, "wt", encoding="utf-8") as rewritten:
        rewritten.write("".join(f"{line}\n" for line in truncated))

    with pytest.raises(ArchiveMismatchError):
        verify_file(path, archived.documents)
