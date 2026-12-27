"""The task engine's clock: the crons that start, ring, watch and close what time does to tasks.

Every step takes its task's lock or claims its row first, so two workers on one tick, or a slow
tick beside the next one, do nothing twice.
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from arq import cron
from arq.cron import CronJob

from app.constants.mail_threads import MAIL_CLOCK_MINUTE
from app.constants.tasks import TASK_START_SECONDS, TIDY_CLOCK_MINUTE
from app.services.tasks.engine.expiring import end_expired
from app.services.tasks.engine.finishing import close_lost
from app.services.tasks.engine.pipelines import start_ahead
from app.services.tasks.engine.reminding import ring_due
from app.services.tasks.engine.starting import start_due
from app.services.tasks.engine.tidying import tidy_up
from app.services.tasks.engine.unanswered import pick_for_the_silent
from app.services.tasks.jobs.mail_thread.asking import ask_the_days_questions
from app.services.tasks.jobs.mail_thread.sweep import read_missed_mail
from app.services.tasks.putting_off import bring_back
from app.services.tasks.watching.checking import check_due
from app.services.tasks.watching.telling import tell_the_blind
from app.workers.task_envelope import ArqJobContext, arq_task
from shared.py.wide_events import log

#: One of the clock's jobs, as the worker calls it.
ClockJob = Callable[[ArqJobContext], Awaitable[str]]


async def start_due_tasks(_ctx: ArqJobContext) -> str:
    """Ring the reminders, ask again what was put off, pick where nobody answered in time, and start what is due."""
    now = datetime.now(UTC)
    rung = await ring_due(now)
    asked_again = await bring_back(now)
    picked = await pick_for_the_silent(now)
    started = await start_due(now)
    log.set(
        tasks_rung=rung,
        tasks_asked_again=asked_again,
        tasks_picked=picked,
        tasks_started=started,
    )
    return f"rung={rung} asked_again={asked_again} picked={picked} started={started}"


async def check_watches(_ctx: ArqJobContext) -> str:
    """Read every watched value that is due for a look."""
    changed = await check_due(datetime.now(UTC))
    log.set(watches_changed=changed)
    return f"changed={changed}"


async def close_what_ended(_ctx: ArqJobContext) -> str:
    """Close runs whose worker died and what is past its last day, and start early work early."""
    now = datetime.now(UTC)
    lost, ended, ahead = await close_lost(now), await end_expired(now), await start_ahead(now)
    log.set(task_runs_lost=lost, tasks_ended=ended, tasks_started_ahead=ahead)
    return f"lost={lost} ended={ended} ahead={ahead}"


async def look_after_mail_threads(_ctx: ArqJobContext) -> str:
    """Read followed threads for missed mail at their users' dawn, and ask the day's questions by nine."""
    now = datetime.now(UTC)
    changed, asked = await read_missed_mail(now), await ask_the_days_questions(now)
    log.set(mail_threads_changed=changed, mail_questions_asked=asked)
    return f"changed={changed} asked={asked}"


async def tell_what_is_unseen(_ctx: ArqJobContext) -> str:
    """Tell the users of watches that have not been proven to see their source in time.

    Apart from the checks on purpose: it holds them to their deadlines, whatever stopped them.
    """
    told = await tell_the_blind(datetime.now(UTC))
    log.set(watches_blind_told=told)
    return f"told={told}"


async def tidy_untouched_tasks(_ctx: ArqJobContext) -> str:
    """Ask about the tasks nobody touches, and close those nobody kept, where it is Sunday morning."""
    told = await tidy_up(datetime.now(UTC))
    log.set(users_tidied=told)
    return f"told={told}"


def task_clock_crons() -> list[CronJob]:
    """Return the engine's crons: starts every few seconds, the rest once a minute, mail threads by the hour."""
    return [
        cron(arq_task(start_due_tasks), second=set(TASK_START_SECONDS)),
        cron(arq_task(check_watches), second=5),
        cron(arq_task(close_what_ended), second=35),
        cron(arq_task(look_after_mail_threads), minute=MAIL_CLOCK_MINUTE, second=50),
        cron(arq_task(tell_what_is_unseen), second=45),
        cron(arq_task(tidy_untouched_tasks), minute=set(TIDY_CLOCK_MINUTE), second=20),
    ]
