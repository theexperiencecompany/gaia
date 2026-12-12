"""Export the collections decisions.yaml archives to gzip JSONL files with a checksummed manifest.

Each document is written as canonical MongoDB Extended JSON, so ObjectIds, dates and binary
data round-trip exactly. Nothing is uploaded: the R2 destination is recorded, not used.
"""

import argparse
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
import gzip
import hashlib
import json
from pathlib import Path

from bson import json_util
from bson.json_util import CANONICAL_JSON_OPTIONS
from pymongo.database import Database
import tests.offline_env  # noqa: F401 -- hermetic settings before the app import; this tool never touches Postgres

from gaia_db_migration.plan import ARCHIVE_ACTION, decisions
from gaia_db_migration.source import RawDocument, connect_read_only

ARCHIVE_SUFFIX = ".jsonl.gz"
MANIFEST_NAME = "manifest.json"
UPLOAD_SCHEME = "r2://"
LINE_ENCODING = "utf-8"


class ArchiveMismatchError(RuntimeError):
    """An archive file does not hold exactly the documents the source counted."""


@dataclass(frozen=True)
class ArchivedFile:
    """One collection's compressed export."""

    file: str
    documents: int
    bytes: int
    sha256: str


class _HashingWriter:
    """Pass compressed bytes to a file while hashing and counting them."""

    def __init__(self, path: Path) -> None:
        self._file = path.open("wb")
        self.digest = hashlib.sha256()
        self.size = 0

    def write(self, data: bytes, /) -> int:
        self.digest.update(data)
        self.size += len(data)
        return self._file.write(data)

    def flush(self) -> None:
        self._file.flush()

    def close(self) -> None:
        self._file.close()


def archive_collections() -> list[str]:
    """Return the collections decisions.yaml marks for archive, sorted."""
    return sorted(name for name, action in decisions().items() if action == ARCHIVE_ACTION)


def export_collection(db: Database[RawDocument], name: str, out: Path) -> ArchivedFile:
    """Stream one collection, sorted by _id, into out as gzip JSONL and verify the file."""
    expected = db[name].count_documents({})
    path = out / f"{name}{ARCHIVE_SUFFIX}"
    writer = _HashingWriter(path)
    with gzip.GzipFile(filename="", mode="wb", fileobj=writer) as compressed:
        for document in db[name].find({}, sort=[("_id", 1)]):
            line = json_util.dumps(document, json_options=CANONICAL_JSON_OPTIONS)
            compressed.write(f"{line}\n".encode(LINE_ENCODING))
    writer.close()
    verify_file(path, expected)
    return ArchivedFile(path.name, expected, writer.size, writer.digest.hexdigest())


def verify_file(path: Path, expected: int) -> None:
    """Decompress path, parse every line back, and raise unless it holds expected documents."""
    lines = 0
    with gzip.open(path, "rt", encoding=LINE_ENCODING) as archived:
        for line in archived:
            json_util.loads(line, json_options=CANONICAL_JSON_OPTIONS)
            lines += 1
    if lines != expected:
        raise ArchiveMismatchError(
            f"{path.name} holds {lines} documents, source counted {expected}"
        )


def export_archive(
    db: Database[RawDocument], out: Path, upload_to: str | None = None
) -> dict[str, object]:
    """Export every archive collection into out and write the manifest next to the files."""
    out.mkdir(parents=True, exist_ok=True)
    files = {name: export_collection(db, name, out) for name in archive_collections()}
    manifest: dict[str, object] = {
        "source_db": db.name,
        "exported_at": datetime.now(UTC).isoformat(),
        "upload_to": upload_to,
        "collections": {name: asdict(archived) for name, archived in files.items()},
    }
    (out / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def _upload_url(value: str) -> str:
    """Accept only an r2://bucket/prefix destination."""
    if not value.startswith(UPLOAD_SCHEME) or len(value) == len(UPLOAD_SCHEME):
        raise argparse.ArgumentTypeError(f"expected {UPLOAD_SCHEME}bucket/prefix, got {value!r}")
    return value.rstrip("/")


def main() -> None:
    """Export the archive collections from the read-only source and list what would be uploaded."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="directory for the archive files")
    parser.add_argument("--upload-to", type=_upload_url, help="intended r2://bucket/prefix")
    args = parser.parse_args()
    manifest = export_archive(connect_read_only(), args.out, args.upload_to)
    print(json.dumps(manifest, indent=2))
    if args.upload_to is None:
        return
    # The upload is deliberately left to the cutover runbook: this tool holds no credentials.
    names = [f"{name}{ARCHIVE_SUFFIX}" for name in archive_collections()] + [MANIFEST_NAME]
    for name in names:
        print(f"would upload {args.out / name} -> {args.upload_to}/{name}")
