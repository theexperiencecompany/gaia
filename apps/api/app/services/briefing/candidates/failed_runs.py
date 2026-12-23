"""Task runs that failed since the last brief, as candidates the user may want to retry.

A task whose latest finished run succeeded after its failures recovered: it needs
nothing, and its item says how often it failed before it did.
"""

from collections.abc import Collection
from datetime import datetime

from app.constants.briefing import (
    GAIA_APP_NAME,
    GAIA_SOURCE,
    BriefAction,
)
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.tasks import task_repository
from app.models.brief_candidate_models import (
    BriefCandidate,
    CandidateOrigin,
    GaiaRef,
    GaiaRefKind,
)
from app.models.brief_item_models import ItemState
from app.models.task_models import TaskRunDocument

# Runs the brief reads, newest first, enough for a task running hourly all day.
_RUNS_READ = 200
_FINISHED = frozenset({"success", "failed"})


def _candidate(title: str, runs: list[TaskRunDocument]) -> BriefCandidate | None:
    """Say how one task's runs since went: still failing, recovered, or None with no failure."""
    failures = [r for r in runs if r.status == "failed"]
    if not failures:
        return None
    times = f"failed {len(failures)} time(s) since the last brief"
    latest = next(r for r in runs if r.status in _FINISHED)
    task = GaiaRef(kind=GaiaRefKind.TASK, id=latest.task_id)
    if latest.status == "success":
        return BriefCandidate(
            origin=CandidateOrigin.FAILED_RUN,
            source=GAIA_SOURCE,
            app=GAIA_APP_NAME,
            seen_as=task,
            state=ItemState.NOTE,
            title=f"{title} recovered",
            detail=f"{times}, then its latest run succeeded",
        )
    return BriefCandidate(
        origin=CandidateOrigin.FAILED_RUN,
        source=GAIA_SOURCE,
        app=GAIA_APP_NAME,
        seen_as=task,
        state=ItemState.FAILED,
        title=f"{title} failed",
        detail=" | ".join(part for part in (failures[0].error_message, times) if part),
        action=BriefAction.RETRY,
    )


async def failed_run_candidates(
    user_id: str, since: datetime, covered: Collection[str]
) -> list[BriefCandidate]:
    """Return one candidate per task whose runs failed since, newest first, saying whether it recovered.

    The covered tasks are left to the candidates that already say they failed or finished.
    """
    runs = await task_run_repository.of_user_since(user_id, since, limit=_RUNS_READ)
    failing = {r.task_id for r in runs if r.status == "failed"} - set(covered)
    if not failing:
        return []
    titles = await task_repository.titles(user_id, failing)
    by_task: dict[str, list[TaskRunDocument]] = {}
    for run in runs:
        if run.task_id in titles:
            by_task.setdefault(run.task_id, []).append(run)
    return [c for task_id, group in by_task.items() if (c := _candidate(titles[task_id], group))]
