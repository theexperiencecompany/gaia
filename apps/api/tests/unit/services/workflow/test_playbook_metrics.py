"""The playbook series an alert reads are created at zero, under their real labels."""

from prometheus_client import REGISTRY

from app.models.playbook_models import PlaybookRefusal
from app.services.workflow.playbook.metrics import (
    REPLAY_STATUSES,
    PlaybookLearning,
    create_alerted_series,
    record_learning,
)


def _label_sets(metric: str) -> list[dict[str, str]]:
    return [
        dict(sample.labels)
        for family in REGISTRY.collect()
        if family.name == metric
        for sample in family.samples
        if sample.name == f"{metric}_total"
    ]


def test_giving_up_on_writing_one_is_created_and_counted() -> None:
    create_alerted_series()
    gave_up = {"outcome": "gave_up", "reason": "none"}
    assert gave_up in _label_sets("gaia_playbook_learn")
    assert "None" not in {
        value for labels in _label_sets("gaia_playbook_learn") for value in labels.values()
    }

    before = REGISTRY.get_sample_value("gaia_playbook_learn_total", gave_up)
    record_learning(PlaybookLearning.GAVE_UP)
    record_learning(PlaybookLearning.REFUSED, PlaybookRefusal.RUN_NOT_COVERED)
    assert REGISTRY.get_sample_value("gaia_playbook_learn_total", gave_up) == (before or 0) + 1
    assert {"outcome": "refused", "reason": "run_not_covered"} in _label_sets("gaia_playbook_learn")


def test_every_replay_status_is_created() -> None:
    create_alerted_series()

    present = {labels["status"] for labels in _label_sets("gaia_playbook_replay")}

    assert {status.value for status in REPLAY_STATUSES} <= present
    assert "None" not in present
