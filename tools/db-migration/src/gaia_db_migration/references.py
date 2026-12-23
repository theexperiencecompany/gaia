"""Resolve each document's references against the keys the target holds.

The transfer learns keys as it loads each table; the verifier reads them from the target. Both
resolve a document through apply_references, so a reference the transfer nulled is the one the
verifier expects null, and a document the transfer dropped is one the verifier expects missing.
"""

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import cast

from app.db.tables.columns import OWNER
from gaia_db_migration.source import RawDocument
from gaia_db_migration.spec import KeySet, OnMissing, Quarantined, Reference

KeyTuple = tuple[str, ...]


@dataclass
class KeyIndex:
    """The keys each referenced table holds, filled as tables load (or read from the target)."""

    keys: dict[KeySet, set[KeyTuple]] = field(default_factory=dict)
    #: How often each reference was nulled or pruned, by reference name.
    resolved: Counter[str] = field(default_factory=Counter)

    def holds(self, target: KeySet, key: KeyTuple) -> bool:
        known = self.keys.get(target)
        if known is None:
            raise KeyError(f"{target.table}{target.columns} is not loaded yet")
        return key in known

    def add(self, target: KeySet, keys: Iterable[KeyTuple]) -> None:
        self.keys.setdefault(target, set()).update(keys)


def get_path(document: Mapping[str, object], path: str) -> object:
    """Return the value at a dotted path, None when any step is missing."""
    value: object = document
    for part in path.split("."):
        if not isinstance(value, Mapping):
            return None
        value = value.get(part)
    return value


def set_path(document: RawDocument, path: str, value: object) -> None:
    """Set the value at a dotted path whose parents exist."""
    *parents, last = path.split(".")
    node = document
    for part in parents:
        node = node[part]
    node[last] = value


def clear_path(document: RawDocument, path: str, *, keeps_key: bool = False) -> None:
    """Null a top-level path, or a nested one that keeps_key; remove any other nested one.

    A removed key is one whose sub-document's model has no null for it.
    """
    if "." not in path or keeps_key:
        set_path(document, path, None)
        return
    *parents, last = path.split(".")
    node = document
    for part in parents:
        node = node[part]
    del node[last]


def apply_references(
    document: RawDocument,
    references: Iterable[Reference],
    index: KeyIndex,
    *,
    include_deferred: bool = False,
) -> RawDocument:
    """Null, prune or refuse each dangling reference, as its foreign key's ON DELETE would.

    A deferred reference's target loads after its document, so the transfer resolves it in the
    link pass instead; the verifier, reading a fully loaded target, resolves it here.
    """
    for reference in references:
        if reference.deferred is not None and not include_deferred:
            continue
        resolve(document, reference, index)
    return document


def resolve(document: RawDocument, reference: Reference, index: KeyIndex) -> None:
    """Resolve one reference in place."""
    if reference.when and get_path(document, reference.when.path) != reference.when.value:
        return
    if reference.on_missing is OnMissing.PRUNE:
        (path,) = reference.paths
        ids = get_path(document, path)
        if isinstance(ids, list):
            kept = [i for i in ids if index.holds(reference.target, (str(i),))]
            if len(kept) != len(ids):
                index.resolved[reference.name] += len(ids) - len(kept)
                set_path(document, path, kept)
        return
    if reference.on_missing is OnMissing.DROP_ITEM:
        drop_dangling_items(document, reference, index)
        return
    values = [get_path(document, path) for path in reference.paths]
    if any(value is None for value in values):
        return
    key = tuple(str(value) for value in values)
    if index.holds(reference.target, key):
        return
    if reference.on_missing is OnMissing.DROP:
        raise Quarantined(f"orphan: {reference.name} names no row")
    index.resolved[reference.name] += 1
    # An owned key's SET NULL (column) clears the id and keeps the row's owner.
    owner_kept = OWNER if len(reference.paths) > 1 else None
    for path in reference.paths:
        if path != owner_kept:
            clear_path(document, path, keeps_key=reference.keeps_key)


def drop_dangling_items(document: RawDocument, reference: Reference, index: KeyIndex) -> None:
    """Remove the items of the first list along the reference's path whose key names no row.

    The sub-documents above the list are copied, never changed in place: they are the stored ones.
    """
    (path,) = reference.paths
    parts = path.split(".")
    for depth in range(1, len(parts)):
        items = get_path(document, ".".join(parts[:depth]))
        if isinstance(items, list):
            break
    else:
        return
    key_path = ".".join(parts[depth:])
    kept = []
    for item in cast("list[Mapping[str, object]]", items):
        key = get_path(item, key_path)
        if key is None or index.holds(reference.target, (str(key),)):
            kept.append(item)
    if len(kept) != len(items):
        index.resolved[reference.name] += len(items) - len(kept)
        document[parts[0]] = _replaced(document, parts[:depth], kept)[parts[0]]


def _replaced(node: Mapping[str, object], parts: list[str], value: object) -> dict[str, object]:
    """Return a copy of node with value at the path parts, copying each sub-document on the way."""
    head, *rest = parts
    child = node[head]
    if not rest:
        return {**node, head: value}
    if not isinstance(child, Mapping):
        raise TypeError(f"{head} holds no sub-document")
    return {**node, head: _replaced(cast("Mapping[str, object]", child), rest, value)}
