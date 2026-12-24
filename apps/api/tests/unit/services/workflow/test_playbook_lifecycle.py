"""When a playbook may do a run, when it is given up on, and when one is written."""

from datetime import UTC, datetime

import pytest

from app.models.playbook_models import PlaybookDocument, PlaybookRunStatus, ToolStep
from app.services.workflow.playbook.lifecycle import is_broken, is_given_up, should_learn

NOW = datetime(2026, 12, 24, tzinfo=UTC)
NEVER_RUN, CLEAN = PlaybookRunStatus.NOT_RUN, PlaybookRunStatus.SUCCESS
STOPPED, DOUBTED = PlaybookRunStatus.FAILED, PlaybookRunStatus.SUSPECT


def _playbook(status: PlaybookRunStatus, breaks: int = 0) -> PlaybookDocument:
    return PlaybookDocument(
        task_id="t1",
        user_id="u1",
        task_hash="h",
        description="d",
        steps=[ToolStep(tool="list_tasks")],
        created_at=NOW,
        updated_at=NOW,
        last_run_status=status,
        breaks=breaks,
    )


@pytest.mark.parametrize(
    ("status", "broken"),
    [(NEVER_RUN, False), (CLEAN, False), (STOPPED, True), (DOUBTED, True)],
)
def test_one_broken_replay_hands_the_runs_back_to_the_agent(
    status: PlaybookRunStatus, broken: bool
) -> None:
    assert is_broken(_playbook(status)) is broken


@pytest.mark.parametrize(("breaks", "given_up"), [(0, False), (2, False), (3, True), (4, True)])
def test_three_bodies_that_broke_in_a_row_are_enough(breaks: int, given_up: bool) -> None:
    assert is_given_up(_playbook(STOPPED, breaks)) is given_up


def test_with_none_it_is_tried_after_three_runs_and_then_ever_more_rarely() -> None:
    tried = [runs for runs in range(60) if should_learn(None, runs)]
    assert tried == [3, 6, 12, 24]


@pytest.mark.parametrize(
    ("status", "runs", "learns"),
    [
        (STOPPED, 3, True),
        (STOPPED, 4, True),
        (DOUBTED, 40, True),
        # Too few runs of these words to write one from.
        (STOPPED, 2, False),
        (CLEAN, 3, False),
        (NEVER_RUN, 6, False),
    ],
)
def test_a_broken_one_is_written_again_at_once_and_a_working_one_never(
    status: PlaybookRunStatus, runs: int, learns: bool
) -> None:
    assert should_learn(_playbook(status), runs) is learns
