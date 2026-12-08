"""Every collection's move, in one place: the specs transfer and verify both run."""

from app.db.tables import metadata
from app.db.tables.columns import closed_sets
from gaia_db_migration.mapping.automation import AUTOMATION_SPECS
from gaia_db_migration.mapping.briefings import BRIEFING_SPECS
from gaia_db_migration.mapping.content import CONTENT_SPECS
from gaia_db_migration.mapping.conversations import CONVERSATION_SPECS
from gaia_db_migration.mapping.identity import USER_SPECS
from gaia_db_migration.mapping.integrations import INTEGRATION_SPECS
from gaia_db_migration.mapping.leaf import LEAF_SPECS
from gaia_db_migration.mapping.productivity import PRODUCTIVITY_SPECS
from gaia_db_migration.paths import ARRAY_MARKER
from gaia_db_migration.spec import CollectionSpec

SPECS: tuple[CollectionSpec, ...] = (
    *USER_SPECS,
    *CONVERSATION_SPECS,
    *PRODUCTIVITY_SPECS,
    *AUTOMATION_SPECS,
    *BRIEFING_SPECS,
    *INTEGRATION_SPECS,
    *CONTENT_SPECS,
    *LEAF_SPECS,
)


def reference_paths(collection: str) -> frozenset[str]:
    """Every stored path a spec of collection resolves against another table."""
    return frozenset(
        path
        for spec in SPECS
        if spec.collection == collection
        for reference in spec.references
        for path in reference.paths
    )


def closed_paths(collection: str) -> dict[str, frozenset[str]]:
    """Every top-level stored path whose table column a CHECK closes to a value set, with the set.

    Read by the column's name: a member of a code-defined set is never personal data, so a
    renamed field that happens to hold one is still safe to keep.
    """
    paths: dict[str, frozenset[str]] = {}
    for spec in SPECS:
        if spec.collection != collection:
            continue
        for closed in closed_sets(metadata.tables[spec.tables[0]]):
            path = closed.column + (ARRAY_MARKER if closed.each_element else "")
            paths[path] = paths.get(path, frozenset()) | closed.values
    return paths
