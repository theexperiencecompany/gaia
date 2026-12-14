from datetime import UTC, datetime

from gaia_db_migration.mapping import SPECS
from gaia_db_migration.spec import OnMissing
from gaia_db_migration.transfer import Run, _resolve_within

NOW = datetime(2026, 1, 1, tzinfo=UTC)
USER = "6ac74a19fa5dfaf1f5770471"
KEPT = "6ac74a19fa5dfaf1f5770a01"
OTHER = "6ac74a19fa5dfaf1f5770a02"
GONE = "6ac74a19fa5dfaf1f5770a03"


def _todo(todo_id: str, references: list[str]) -> dict[str, object]:
    return {
        "_id": todo_id,
        "user_id": USER,
        "title": "t",
        "references": references,
        "created_at": NOW,
        "updated_at": NOW,
        "activity_at": NOW,
    }


def test_references_to_a_todo_that_did_not_move_are_pruned_from_the_rows() -> None:
    spec = next(s for s in SPECS if s.collection == "todos")
    within = [
        (reference.paths[0], reference.target.table, reference.on_missing)
        for reference in spec.references
        if reference.paths == ("references",)
    ]
    documents = [_todo(KEPT, [OTHER, GONE, OTHER]), _todo(OTHER, [])]
    for normalise in spec.normalisers:
        documents = [normalise(document) for document in documents]
    held = [(document, spec.move(document).rows) for document in documents]
    run = Run()

    [kept] = _resolve_within(spec, held, within, run)

    by_id = {str(document["_id"]): rows for document, rows in kept}
    assert [row["referenced_todo_id"] for row in by_id[KEPT]["todo_references"]] == [OTHER]
    assert within == [("references", "todos", OnMissing.PRUNE)]
    assert run.index.resolved["prune references -> todos"] == 1
