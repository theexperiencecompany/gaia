from datetime import UTC, datetime

from gaia_db_migration.anonymise import Anonymiser
from gaia_db_migration.mapping import SPECS
from gaia_db_migration.model_policy import collection_models, policy_for
from gaia_db_migration.pii import PiiGuard
from gaia_db_migration.spec import Quarantined
import pytest

SPEC = next(spec for spec in SPECS if spec.collection == "deploy_steps")
APPLIED = datetime(2026, 11, 1, tzinfo=UTC)


def _normalised(document: dict[str, object]) -> dict[str, object]:
    for normalise in SPEC.normalisers:
        document = normalise(document)
    return document


def test_an_applied_step_moves_as_its_row_so_the_release_never_reruns_it() -> None:
    document = _normalised(
        {
            "_id": "fill_memory_vectors",
            "applied_at": APPLIED,
            "claimed_by": "x",
            "claimed_at": APPLIED,
        }
    )

    moved = SPEC.move(document)

    assert moved.rows == {"deploy_steps": [{"name": "fill_memory_vectors", "applied_at": APPLIED}]}


def test_a_step_claimed_but_never_finished_is_left_to_run_again() -> None:
    with pytest.raises(Quarantined, match="never finished"):
        _normalised({"_id": "drain_browser_jobs", "applied_at": None, "claimed_by": "x"})


def test_the_snapshot_keeps_a_release_step_name_the_code_defined() -> None:
    anonymiser = Anonymiser(guard=PiiGuard(), schema=frozenset(), collection="deploy_steps")
    policy = policy_for(collection_models()["deploy_steps"], code_named_id=True)

    kept = anonymiser.document({"_id": "fill_memory_vectors", "applied_at": APPLIED}, policy)

    assert kept["_id"] == "fill_memory_vectors"
