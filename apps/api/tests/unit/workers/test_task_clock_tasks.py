"""The task engine's clock jobs: each does its steps at one moment and says what they came to."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from app.constants.tasks import TASK_START_SECONDS
from app.workers.task_envelope import ArqJobContext
from app.workers.tasks import task_clock_tasks as clock
from shared.py.wide_events import log, log_context

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("job", "steps", "says", "logged"),
    [
        (
            clock.start_due_tasks,
            {"ring_due": 1, "pick_for_the_silent": 3, "start_due": 2},
            "rung=1 picked=3 started=2",
            {"tasks_rung": 1, "tasks_picked": 3, "tasks_started": 2},
        ),
        (clock.check_watches, {"check_due": 3}, "changed=3", {"watches_changed": 3}),
        (
            clock.tell_what_is_unseen,
            {"tell_the_blind": 2},
            "told=2",
            {"watches_blind_told": 2},
        ),
        (
            clock.close_what_ended,
            {"close_lost": 1, "end_expired": 2, "start_ahead": 3},
            "lost=1 ended=2 ahead=3",
            {"task_runs_lost": 1, "tasks_ended": 2, "tasks_started_ahead": 3},
        ),
        (
            clock.look_after_mail_threads,
            {"read_missed_mail": 4, "ask_the_days_questions": 5},
            "changed=4 asked=5",
            {"mail_threads_changed": 4, "mail_questions_asked": 5},
        ),
    ],
    ids=lambda given: getattr(given, "__name__", ""),
)
async def test_a_clock_job_does_its_steps_now_and_says_what_they_came_to(
    monkeypatch: pytest.MonkeyPatch,
    job: clock.ClockJob,
    steps: dict[str, int],
    says: str,
    logged: dict[str, int],
) -> None:
    done = {name: AsyncMock(return_value=count) for name, count in steps.items()}
    for name, step in done.items():
        monkeypatch.setattr(clock, name, step)
    ctx: ArqJobContext = {}

    async with log_context("clock"):
        assert await job(ctx) == says
        assert logged.items() <= dict(log.get()).items()

    moments = {step.await_args.args for step in done.values() if step.await_args is not None}
    [(now,)] = moments
    assert now.tzinfo is UTC
    assert abs(datetime.now(UTC) - now) < timedelta(minutes=1)


def test_mail_threads_are_looked_after_once_an_hour() -> None:
    crons = {cron.name: cron for cron in clock.task_clock_crons()}
    assert crons.keys() == {
        "cron:start_due_tasks",
        "cron:check_watches",
        "cron:close_what_ended",
        "cron:look_after_mail_threads",
        "cron:tell_what_is_unseen",
    }
    # What starts tasks cannot wait for the minute to turn.
    assert crons["cron:start_due_tasks"].second == set(TASK_START_SECONDS)
    mail = crons["cron:look_after_mail_threads"]
    assert (mail.hour, mail.minute, mail.second) == (None, 10, 50)
    # Users are told what GAIA can't see apart from the checks, so nothing that holds those up can stop it.
    each_minute = ("check_watches", "close_what_ended", "tell_what_is_unseen")
    assert [crons[f"cron:{name}"].second for name in each_minute] == [5, 35, 45]
