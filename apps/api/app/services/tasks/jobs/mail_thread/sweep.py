"""The daily read of every followed thread, for mail no event told of and threads never read before.

Gmail's events are sometimes lost, and a thread is looked at only when something is on it, so each
morning code compares every followed thread with what was last dealt with. No model is asked here.
"""

from datetime import datetime, tzinfo
from functools import partial

from app.constants.mail_threads import MAIL_SWEEP_HOUR
from app.constants.task_work import TaskCompleter
from app.constants.triggers import GMAIL_THREAD_MAIL_TRIGGER_NAMES
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.models.mail_thread_models import ThreadState
from app.models.task_models import TaskDocument
from app.services.mail.thread_reader import HeadMessage, read_head
from app.services.tasks.engine.arriving import Pace, receive
from app.services.tasks.engine.closing import close_if_open
from app.services.tasks.engine.one_by_one import one_by_one
from app.services.tasks.jobs.mail_thread.facts import thread_of
from app.services.tasks.jobs.mail_thread.standing import DraftStanding, read_standing
from app.services.tasks.jobs.mail_thread.states import state_of_flags
from app.services.tasks.jobs.mail_thread.timing import closes_at, nudge_at
from app.utils.timezone import Timezone
from shared.py.wide_events import log


async def read_missed_mail(now: datetime) -> int:
    """Read the threads of each user whose morning it is; return how many are to be looked at or were let go."""
    changed = 0
    for user_id, timezone in (await task_repository.followers_of_mail()).items():
        zone = Timezone.parse_strict(timezone).tzinfo
        if now.astimezone(zone).hour != MAIL_SWEEP_HOUR:
            continue
        threads = await task_repository.followed_threads(user_id)
        changed += await one_by_one(threads, partial(read_if_new, zone=zone), now)
    return changed


async def read_if_new(task: TaskDocument, now: datetime, *, zone: tzinfo) -> bool:
    """Have a thread with unread mail read; close one that is gone, GAIA's own, or long quiet."""
    head = await read_head(task.user_id, thread_of(task), task.external_ref_account)
    if head is None or head.newest is None or head.is_only_gaias:
        return await close_if_open(task, TaskCompleter.SYSTEM, now)
    kept = await task_repository.mail_thread(task.id)
    if kept is not None and kept.last_message_id == head.newest.id:
        if await read_standing(task, kept, head) is not DraftStanding.SENT:
            return False
    if kept is None and _went_quiet(task, head.newest, zone, now):
        return await close_if_open(task, TaskCompleter.SYSTEM, now)
    return await _have_it_read(task, head.newest, now)


def _went_quiet(task: TaskDocument, newest: HeadMessage, zone: tzinfo, now: datetime) -> bool:
    """Whether a thread from before threads closed by themselves would have closed by now."""
    state = state_of_flags(task.flags) or ThreadState.NEEDS_REPLY
    is_waiting = state is ThreadState.WAITING_FOR_REPLY
    nudge = nudge_at(newest.at, newest.at, zone) if is_waiting else None
    return closes_at(state, newest.at, zone, act_by=task.due_on, nudge=nudge) <= now


async def _have_it_read(task: TaskDocument, newest: HeadMessage, now: datetime) -> bool:
    """Tell the task of a message as its event would have; one its runs keep failing on comes back each day."""
    triggers = (await task_trigger_repository.for_tasks(task.user_id, [task.id])).get(task.id, [])
    listener = next(
        (t for t in triggers if t.trigger_name in GMAIL_THREAD_MAIL_TRIGGER_NAMES), None
    )
    if listener is None:
        log.error("mail_threads.no_listener", task_id=task.id)
        return False
    found = {"thread_id": thread_of(task), "message_id": newest.id}
    return await receive(
        listener, f"dawn:{newest.id}:{now.date()}", found, now, Pace(is_urgent=True)
    )
