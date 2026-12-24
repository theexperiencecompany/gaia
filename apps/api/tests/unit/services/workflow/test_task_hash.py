"""The fingerprint a playbook keeps of the task it was written for."""

import pytest

from app.services.workflow.playbook.task_hash import task_hash

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("title", "body", "digest"),
    [
        (
            "Résumé des mails",
            "Envoie-le à 9 h",
            "1c59a23225016f0e01429e9d85bf2ae08f30e1927e7949598f745a555c1daf6e",
        ),
        (
            "Stand-up notes",
            None,
            "0abba9137ef0ec4350c8e36f5daaa5b19f67e5bdaa81fa97f632533e7f9acde6",
        ),
    ],
)
def test_a_saved_playbook_still_fits_its_task_after_a_release(
    title: str, body: str | None, digest: str
) -> None:
    """Saved with every playbook: another digest for the same words would throw them all away."""
    assert task_hash(title, body) == digest


def test_a_task_that_asks_for_something_else_has_another() -> None:
    asked = task_hash("Digest", "Sum up my inbox")

    assert asked != task_hash("Digest", "Sum up my calendar")
    assert asked != task_hash("Weekly digest", "Sum up my inbox")
    assert task_hash("Digest", "") == task_hash("Digest", None)
