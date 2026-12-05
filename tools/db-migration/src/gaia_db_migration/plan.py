"""Which collections a run moves, in what order, and the checks before it touches the target.

decisions.yaml is the founder's list: every source collection needs an entry, and every
migrate or schema-only collection needs a spec. The order follows the references between
specs, so a row's targets are loaded before it; a reference inside a cycle is deferred.
"""

from collections.abc import Iterable, Sequence
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

import yaml

from gaia_db_migration.spec import CollectionSpec, KeySet

DECISIONS_PATH = Path(__file__).resolve().parents[2] / "decisions.yaml"
MOVED_ACTIONS = frozenset({"migrate", "schema-only"})
ARCHIVE_ACTION = "archive"


class UndecidedCollectionError(RuntimeError):
    """A source collection has no entry in decisions.yaml, or a moved one has no spec."""


def decisions() -> dict[str, str]:
    """Return each collection's action from decisions.yaml."""
    loaded = yaml.safe_load(DECISIONS_PATH.read_text())["collections"]
    return {str(name): str(entry["action"]) for name, entry in loaded.items()}


def check_decided(source_collections: Iterable[str], specs: Sequence[CollectionSpec]) -> None:
    """Refuse a source collection decisions.yaml does not name, and a moved one no spec moves."""
    actions = decisions()
    undecided = sorted(set(source_collections) - set(actions) - {"system.views"})
    if undecided:
        raise UndecidedCollectionError(f"decisions.yaml has no entry for {undecided}")
    moved = {name for name, action in actions.items() if action in MOVED_ACTIONS}
    unspecified = sorted(moved - {spec.collection for spec in specs})
    if unspecified:
        raise UndecidedCollectionError(f"no transfer spec moves {unspecified}")
    unmoved = sorted({spec.collection for spec in specs} - moved)
    if unmoved:
        raise UndecidedCollectionError(
            f"specs move {unmoved}, which decisions.yaml does not migrate"
        )


def writers_of(specs: Sequence[CollectionSpec]) -> dict[str, list[int]]:
    """Return, for each table, the positions of the specs that write its rows."""
    writers: dict[str, list[int]] = {}
    for index, spec in enumerate(specs):
        for table in spec.tables:
            writers.setdefault(table, []).append(index)
    return writers


def load_order(specs: Sequence[CollectionSpec]) -> list[CollectionSpec]:
    """Order specs so every writer of each undeferred reference's table loads before its reader.

    A reference into the spec's own tables is resolved inside its load; a superseding key is a
    reference to every other writer of that table.
    """
    writers = writers_of(specs)
    graph: dict[int, set[int]] = {index: set() for index in range(len(specs))}
    for index, spec in enumerate(specs):
        references = [r for r in spec.references if r.deferred is None]
        if spec.superseded_by is not None:
            references.append(spec.superseded_by)
        for reference in references:
            if reference.target.table in spec.tables and reference is not spec.superseded_by:
                continue
            graph[index].update(w for w in writers.get(reference.target.table, []) if w != index)
    try:
        order = list(TopologicalSorter(graph).static_order())
    except CycleError as error:
        raise ValueError(f"reference cycle without a deferred reference: {error.args[1]}") from None
    return [specs[index] for index in order]


def referenced_keys(specs: Sequence[CollectionSpec]) -> set[KeySet]:
    keys = {reference.target for spec in specs for reference in spec.references}
    return keys | {spec.superseded_by.target for spec in specs if spec.superseded_by is not None}
