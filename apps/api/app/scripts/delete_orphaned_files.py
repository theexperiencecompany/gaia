#!/usr/bin/env python3
"""Delete the chat files on Cloudinary that nothing in the database names any more. DRY RUN by default.

Deleting a chat used to delete its rows and leave its files at their public addresses. A deletion now
owes them to the outbox (app/services/deleted_chats.py); this removes the ones left before that, those of
accounts erased since included. An asset goes only when all of this holds:

- its name is one GAIA gave a file of a chat (_CHAT_FILES). Profile pictures, support attachments
  and every name this script does not know are counted and kept;
- it is older than --older-than-days, so nothing being saved right now is judged;
- its unique id appears in no text or JSON column of any table.

Usage (inside the deployment's API container, so the database and Cloudinary belong together)::

    python -m app.scripts.delete_orphaned_files                          # counts, deletes nothing
    python -m app.scripts.delete_orphaned_files --list /tmp/orphans.txt  # and writes their addresses
    python -m app.scripts.delete_orphaned_files --execute --cloud <name> --expect <count>

Safety: --execute refuses outside production, unless --cloud and --expect repeat what the dry run
printed, and when the database names none of the files (it is not this account's database). A
deleted file cannot be brought back. Safe to run again: it finds what is left.
"""

import argparse
import asyncio
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import batched
from pathlib import Path
import re
import sys

import cloudinary
import cloudinary.api
from pydantic import BaseModel
from sqlalchemy import (
    ARRAY,
    ColumnElement,
    Select,
    Text,
    any_,
    cast as sql_cast,
    func,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import make_url
from sqlalchemy.schema import Table

from app.config.deployment import DeploymentKind
from app.config.settings import settings
from app.constants.files import CLOUDINARY_IMAGE, CLOUDINARY_RAW
from app.core.provider_registration import boot_process
from app.db.postgresql import get_db_session, run_with_postgres
from app.db.tables import metadata
from app.services.blob_store import CloudinaryBlobStore
from app.services.cloudinary_config import require_cloudinary

_UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_IMAGE = r"generated_image_[a-z0-9-]*_[0-9a-f]{8}"
#: How each kind of chat file is or was named, with the part that is its alone in brackets.
_CHAT_FILES = {
    "uploads": re.compile(rf"file_({_UUID})_.*"),
    "images": re.compile(rf"({_IMAGE})"),
    "charts (2025)": re.compile(rf"charts/.*_({_UUID})"),
    "documents GAIA wrote (2025)": re.compile(rf"({_UUID})_.*"),
    "pages GAIA photographed (2025)": re.compile(rf"screenshots/.*_({_UUID})"),
}
#: What Cloudinary files an asset under; an older upload let it choose, so audio may be a video.
_RESOURCE_TYPES = (CLOUDINARY_IMAGE, CLOUDINARY_RAW, "video")
#: Cloudinary's largest page.
_ASSETS_PER_PAGE = 500
#: Table blocks one statement reads, 8 kB each.
_BLOCKS_PER_READ = 1000
_BLOCKS_OF = text(
    "SELECT pg_relation_size(CAST(:table AS regclass)) / current_setting('block_size')::int"
)
_DELETED_PER_ROUND = 500


class _Asset(BaseModel):
    """One stored asset, as Cloudinary lists it."""

    public_id: str
    secure_url: str
    created_at: datetime
    bytes: int = 0


class _Page(BaseModel):
    resources: list[_Asset]
    next_cursor: str | None = None


@dataclass(frozen=True)
class ChatFile:
    """An asset that is a chat's file, and the id by which the database would name it."""

    kind: str
    handle: str
    asset: _Asset


def _assets() -> Iterator[_Asset]:
    """List every uploaded asset of the account."""
    for resource_type in _RESOURCE_TYPES:
        after: dict[str, str] = {}
        while True:
            page = _Page.model_validate(
                cloudinary.api.resources(
                    type="upload",
                    resource_type=resource_type,
                    max_results=_ASSETS_PER_PAGE,
                    **after,
                )
            )
            yield from page.resources
            if page.next_cursor is None:
                break
            after = {"next_cursor": page.next_cursor}


def chat_file(asset: _Asset) -> ChatFile | None:
    """Read an asset's name as a chat file's; None when it is not one."""
    for kind, name in _CHAT_FILES.items():
        if match := name.fullmatch(asset.public_id):
            return ChatFile(kind, match.group(1), asset)
    return None


async def _named_in(table: Table, handles: Sequence[str]) -> set[str]:
    """Return which of the handles any text or JSON column of the table holds.

    Every table is read in full, once, a stretch at a time so no statement runs into its timeout.
    """
    words = [c.cast(Text) for c in table.columns if isinstance(c.type, (Text, JSONB, ARRAY))]
    named: set[str] = set()
    if not words:
        return named
    async with get_db_session() as session:
        blocks = await session.scalar(_BLOCKS_OF, {"table": f'"{table.name}"'})
        for first in range(0, int(blocks or 0) + 1, _BLOCKS_PER_READ):
            named.update(await session.scalars(_named_in_stretch(table, words, first, handles)))
    return named


def _named_in_stretch(
    table: Table, words: Sequence[ColumnElement[str]], first: int, handles: Sequence[str]
) -> Select[tuple[str]]:
    found = func.regexp_matches(
        func.concat_ws(" ", *words), f"({_IMAGE}|{_UUID})", "g", type_=ARRAY(Text)
    ).column_valued("found", joins_implicitly=True)
    handle = found[1]
    return (
        select(handle)
        .select_from(table)
        .where(
            text("ctid >= CAST(:first AS tid) AND ctid < CAST(:after AS tid)").bindparams(
                first=f"({first},0)", after=f"({first + _BLOCKS_PER_READ},0)"
            ),
            handle == any_(sql_cast(list(handles), ARRAY(Text))),
        )
        .distinct()
    )


async def orphans(files: Sequence[ChatFile]) -> list[ChatFile]:
    """Return the files nothing in the database names."""
    unnamed = {file.handle for file in files}
    for table in metadata.sorted_tables:
        if unnamed:
            unnamed -= await _named_in(table, sorted(unnamed))
    return [file for file in files if file.handle in unnamed]


def _print_counts(title: str, files: Sequence[ChatFile]) -> None:
    print(f"{title}: {len(files)}, {sum(f.asset.bytes for f in files) / 1e6:.1f} MB")
    for kind, count in Counter(file.kind for file in files).most_common():
        print(f"  {kind}: {count}")


async def _delete(files: Sequence[ChatFile]) -> int:
    """Delete the files' assets with their cached copies; return how many Cloudinary kept."""
    kept = 0
    for some in batched(files, _DELETED_PER_ROUND):
        try:
            await CloudinaryBlobStore().delete_urls("", [file.asset.secure_url for file in some])
        except* Exception as failed:
            kept += len(failed.exceptions)
            print(f"  not deleted: {failed.exceptions[0]!r} and {len(failed.exceptions) - 1} more")
        print(f"  asked for {len(some)}")
    return kept


async def _run(args: argparse.Namespace) -> int:
    if args.execute and settings.deployment.kind is not DeploymentKind.PRODUCTION:
        sys.exit("ABORT: --execute refuses outside production")
    boot_process()
    require_cloudinary()
    target, cloud = make_url(settings.POSTGRES_URL), cloudinary.config().cloud_name
    print(f"database: {target.host}/{target.database}\ncloudinary: {cloud}")

    # The account is read before the database: a file saved in between is not judged.
    assets = await asyncio.to_thread(lambda: list(_assets()))
    files = [file for asset in assets if (file := chat_file(asset)) is not None]
    before = datetime.now(UTC) - timedelta(days=args.older_than_days)
    old = [file for file in files if file.asset.created_at < before]
    doomed = await orphans(old)

    print(f"assets: {len(assets)}\n  kept, no chat file by its name: {len(assets) - len(files)}")
    print(f"  kept, younger than {args.older_than_days} days: {len(files) - len(old)}")
    _print_counts("chat files older than that", old)
    _print_counts("named nowhere in the database", doomed)
    if args.list:
        args.list.write_text("".join(f"{file.asset.secure_url}\n" for file in doomed))
        print(f"their addresses are in {args.list}")

    if not args.execute:
        print(
            "\nDRY RUN: nothing was deleted. To delete them, for good:\n"
            f"  --execute --cloud {cloud} --expect {len(doomed)}"
        )
        return 0
    if args.cloud != cloud or args.expect != len(doomed):
        sys.exit("ABORT: --cloud and --expect must repeat what this run found")
    if doomed and len(doomed) == len(old):
        sys.exit("ABORT: the database names none of these files, so it is not this account's")
    kept = await _delete(doomed)
    print(f"\ndeleted: {len(doomed) - kept}, still there: {kept}")
    return 1 if kept else 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--older-than-days", type=int, default=7)
    parser.add_argument("--list", type=Path, help="Write the addresses of the orphans to this file")
    parser.add_argument("--execute", action="store_true", help="Actually delete (default: dry run)")
    parser.add_argument("--cloud", help="The Cloudinary cloud name the dry run printed")
    parser.add_argument("--expect", type=int, help="The number of orphans the dry run printed")
    sys.exit(asyncio.run(run_with_postgres(_run(parser.parse_args()))))


if __name__ == "__main__":
    main()
