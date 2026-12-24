"""When a task's playbook may do a run, when it is given up on, and when code writes one.

A body is trusted from the moment it is written until a replay of it breaks: stopped partway, or
finished with a result nobody believes. A broken body is never replayed again. The agent does the
runs until the learner has written another from the newest of them. Bodies that break one after
another, with no clean replay between, are given up on.
"""

from __future__ import annotations

from app.constants.agents import (
    PLAYBOOK_BREAKS_LIMIT,
    PLAYBOOK_LEARN_AT,
    PLAYBOOK_LEARN_FROM_RUNS,
)
from app.models.playbook_models import PlaybookDocument, PlaybookRunStatus
from app.models.task_models import TaskRunDocument
from app.models.workflow_execution_models import DONE_BY_AGENT

_BROKEN = frozenset({PlaybookRunStatus.FAILED, PlaybookRunStatus.SUSPECT})


def is_broken(playbook: PlaybookDocument) -> bool:
    """Whether the newest replay of this body broke, so the agent does the runs."""
    return playbook.last_run_status in _BROKEN


def is_given_up(playbook: PlaybookDocument) -> bool:
    """Whether so many bodies broke in a row that no other is written for these runs."""
    return playbook.breaks >= PLAYBOOK_BREAKS_LIMIT


def shows_how(run: TaskRunDocument) -> bool:
    """Whether GAIA's agent did the whole of a repeating task in this run, its calls on record."""
    return (
        run.task_hash is not None
        and run.status == "success"
        and run.run_mode in DONE_BY_AGENT
        and bool(run.trace)
    )


def should_learn(playbook: PlaybookDocument | None, runs: int) -> bool:
    """Whether to write a playbook now, after runs good runs the agent did for the same words.

    A broken one is written again at once. With none, a try that led nowhere waits for twice as
    many runs as it had, so a task whose calls never settle costs a handful of tries and no more.
    """
    if playbook is not None:
        return is_broken(playbook) and runs >= PLAYBOOK_LEARN_FROM_RUNS
    return runs in PLAYBOOK_LEARN_AT
