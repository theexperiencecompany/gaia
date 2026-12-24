"""A repository's cached row: two writers save it and clear its cached copy while a reader fills it.

Rule: once every save has done its cache work, the cache holds the newest row or nothing. A writer
that died before its cache work is the one exception: the older copy then lives out its TTL.

Why: a save's cache work runs after its commit, so of two saves the older can do its work last.
When each writer stored its own copy, that left the older row cached for a day: a user's change
looked undone, on every page, until the copy expired.

Code, one atomic step each (apps/api/app/db/repositories/):
  save          postgres_cached_base.py _update_one: the UPDATE and its COMMIT
  forget        cache.py forget_entity, one script (bump the version, drop the copy), and the
                generation bump, after the commit
  look          postgres_cached_base.py _read_entity: GET the cached copy
  read_version  cache.py read_entity_version
  read_row      the SELECT and the end of its transaction
  publish       cache.py publish_entity_if_unwritten, one script: store unless the version moved
  crash         the writer's process dies after its commit, before its cache work
"""

from typing import Literal

Writer = Literal["w1", "w2"]
WRITERS = ("w1", "w2")

row = 0
cached = 0
version = 0
saves = 0
writer = {"w1": "idle", "w2": "idle"}
reader = "idle"
seen_version = 0
seen_row = 0


def save(w: Writer) -> None:
    global row, saves
    if writer[w] == "idle":
        saves += 1
        row = saves
        writer[w] = "saved"


def forget(w: Writer) -> None:
    global cached, version
    if writer[w] == "saved":
        version += 1
        cached = -1
        writer[w] = "done"


def crash(w: Writer) -> None:
    if writer[w] == "saved" and all(writer[other] != "dead" for other in WRITERS):
        writer[w] = "dead"


def look() -> None:
    global reader
    if reader == "idle":
        reader = "done" if cached >= 0 else "version"


def read_version() -> None:
    global reader, seen_version
    if reader == "version":
        seen_version = version
        reader = "row"


def read_row() -> None:
    global reader, seen_row
    if reader == "row":
        seen_row = row
        reader = "publish"


def publish() -> None:
    global reader, cached
    if reader == "publish":
        if version == seen_version:
            cached = seen_row
        reader = "done"


def a_settled_cache_holds_the_newest_row() -> bool:
    owed = any(writer[w] in ("saved", "dead") for w in WRITERS)
    return owed or cached in (-1, row)
