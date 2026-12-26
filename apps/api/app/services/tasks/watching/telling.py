"""What becomes of what a watch saw: written down, owed to the user in the same transaction, and worked on when there is more to do.

The user hears of a finding from code, in the page's own words. No run stands between seeing it
and saying it, so nothing can hold it up, talk itself out of it or lose it on the way.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Final

from app.constants import fixed_messages as words
from app.constants.notifications import ProactiveMessageClass
from app.constants.task_work import TaskCompleter
from app.constants.tasks import (
    TASK_RUN_SUMMARY_MAX_CHARS,
    TASK_START_BATCH,
    WATCH_CATCH_UP,
    BlindReason,
    RunCause,
    TaskDelivery,
    TriggerSetter,
    TriggerStatus,
    WatchTemplate,
)
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.repositories.users import user_repository
from app.db.unit_of_work import unit_of_work
from app.models.outbox_models import TaskMessage
from app.models.task_models import (
    TaskDocument,
    TaskEventDocument,
    TaskRunDocument,
    TaskTriggerDocument,
    TaskTriggerUpdate,
    TaskWatch,
    WatchNote,
    WatchSource,
)
from app.models.workflow_execution_models import RunMode
from app.models.workflow_models import TriggerType
from app.services.tasks.engine.closing import close
from app.services.tasks.engine.delivering import owe_result
from app.services.tasks.engine.one_by_one import one_by_one
from app.services.tasks.keeping_up import state_changed
from app.services.tasks.state import has_nothing_left
from app.services.tasks.watching.looked import Finding
from app.utils.general_utils import clip_text
from app.utils.timezone import Timezone
from shared.py.ids import new_object_id
from shared.py.wide_events import log

#: The most new entries one message names.
_NAMED_MAX: Final = 8
_WHY_UNKNOWN: Final = "it doesn't show what I was reading"
_NOT_LOOKED: Final = "something on my side kept me from looking"


@unit_of_work
async def tell_finding(
    task: TaskDocument,
    trigger: TaskTriggerDocument,
    watch: TaskWatch,
    finding: Finding,
    now: datetime,
    *,
    is_wanted: bool = True,
) -> None:
    """Tell what a watch found, start the work the task has beyond telling, and end what is over.

    When what was asked for is that it does not happen in time, its happening ends the watch quietly.
    """
    told = _told(watch, finding)
    is_over = finding.is_over or not is_wanted
    if is_wanted and trigger.set_by is TriggerSetter.USER:
        url = finding.entries[0].link if len(finding.entries) == 1 else None
        run = await _write_down(task, trigger, told, now)
        await _owe(task, run.id, told, url or watch.source.url)
    elif not is_wanted:
        said = words.WATCH_HAPPENED_IN_TIME.format(says=finding.text)
        await _write_down(task, trigger, said, now, delivery=None)
    is_work = is_wanted and (trigger.set_by is TriggerSetter.GAIA or task.body is not None)
    if is_work:
        await _start_work(
            trigger, _as_event(watch, finding, told), f"change:{now.isoformat()}", now
        )
    if finding.doubt is None:
        # What is told with a doubt never ends a watch: it may not have been it.
        await _count(task, trigger, now, is_over=is_over, has_work=is_work)


@unit_of_work
async def tell_never(
    task: TaskDocument, trigger: TaskTriggerDocument, watch: TaskWatch, by: datetime, now: datetime
) -> None:
    """Tell that what was waited for has not happened by its time."""
    user = await user_repository.get(task.user_id)
    day = Timezone.parse_strict(user.timezone if user else None).format(by, "%A %d %B, %H:%M")
    told = words.WATCH_NEVER.format(day=day, sentence=watch.sentence)
    run = await _write_down(task, trigger, told, now)
    await _owe(task, run.id, told, watch.source.url)
    await _count(task, trigger, now, is_over=True, has_work=False)


@unit_of_work
async def tell_back(
    task: TaskDocument,
    trigger: TaskTriggerDocument,
    watch: TaskWatch,
    value: str,
    now: datetime,
) -> None:
    """Tell that a source the user knows was out of sight is not any more."""
    if watch.template is WatchTemplate.UPTIME:
        told = words.SITE_BACK.format(label=watch.source.label)
        await _write_down(task, trigger, told, now)
    else:
        told = words.WATCH_BACK.format(label=watch.source.label, says=value)
    await _owe(task, f"{trigger.id}:back:{now.isoformat()}", told, watch.source.url)


@unit_of_work
async def note_moved(
    task: TaskDocument,
    trigger: TaskTriggerDocument,
    old: WatchSource,
    new: WatchSource,
    now: datetime,
) -> None:
    """Write on the task that a watch reads its thing at another address now, which says the same."""
    said = words.WATCH_MOVED.format(label=old.label, old=old.site or old.url, new=new.url)
    await _write_down(task, trigger, said, now, delivery=None)


async def tell_the_blind(now: datetime) -> int:
    """Tell the users of watches past their time without a proven look, whatever the reason; return how many."""
    unseen = await task_trigger_repository.out_of_sight(now, limit=TASK_START_BATCH)
    return await one_by_one(unseen, _tell_blind, now)


@unit_of_work
async def _tell_blind(seen: TaskTriggerDocument, now: datetime) -> bool:
    task = await task_repository.lock(seen.task_id, user_id=seen.user_id)
    trigger = await task_trigger_repository.get(seen.id, user_id=seen.user_id)
    watch = trigger.watch if trigger is not None else None
    if task is None or trigger is None or watch is None or not task.is_live:
        return False
    if watch.blind_told_at is not None:
        return False
    if watch.blind_since is None:
        await _have_it_looked_at(trigger, now)
        return False
    await task_trigger_repository.note_check(trigger.id, WatchNote(blind_told_at=now))
    why, label = watch.blind_why or _WHY_UNKNOWN, watch.source.label
    if trigger.set_by is TriggerSetter.GAIA:
        cannot: dict[str, object] = {
            "watch": watch.sentence,
            "cannot_read": watch.source.url or label,
            "why": why,
        }
        await _start_work(trigger, cannot, f"blind:{now.isoformat()}", now)
        return True
    is_site = watch.template is WatchTemplate.UPTIME
    told = (words.SITE_DOWN if is_site else words.WATCH_BLIND).format(label=label, why=why)
    if watch.offer is not None:
        told += words.WATCH_ELSEWHERE.format(site=watch.offer.source.place)
    if is_site:
        await _write_down(task, trigger, told, now)
    await _owe(task, f"{trigger.id}:blind:{now.isoformat()}", told, watch.source.url)
    if is_site:
        await _count(task, trigger, now, is_over=False, has_work=False)
    return True


@unit_of_work
async def _have_it_looked_at(trigger: TaskTriggerDocument, now: datetime) -> None:
    """Send a watch that nobody looked at in time to be checked now; its user hears if even that fails."""
    overlooked = WatchNote(
        blind_reason=BlindReason.UNREACHABLE,
        blind_since=now,
        blind_why=_NOT_LOOKED,
        prove_by=now + WATCH_CATCH_UP,
    )
    await task_trigger_repository.note_check(trigger.id, overlooked)
    await task_trigger_repository.update(
        trigger.id, user_id=trigger.user_id, update=TaskTriggerUpdate(next_fire_at=now)
    )
    log.warning("tasks.watch_overlooked", trigger_id=trigger.id)


@unit_of_work
async def have_gaia_look(
    task: TaskDocument, trigger: TaskTriggerDocument, watch: TaskWatch, now: datetime
) -> None:
    """Start a run that looks for itself. Looking is not finding, so only a deadline ends the watch."""
    await _start_work(trigger, {"look_for": watch.sentence}, f"look:{now.isoformat()}", now)
    if watch.template is WatchTemplate.REPLY_BY:
        await _count(task, trigger, now, is_over=True, has_work=True)


def _told(watch: TaskWatch, finding: Finding) -> str:
    """Write what a watch found, for a chat."""
    label, before = watch.source.label, watch.last_value
    if finding.entries:
        told = _named(label, [entry.title for entry in finding.entries])
    elif watch.template is not WatchTemplate.NEW_ITEMS and before and before != finding.text:
        told = words.WATCH_SAYS_NOW.format(label=label, says=finding.text, before=before)
    else:
        told = words.WATCH_SAYS.format(label=label, says=finding.text)
    if finding.doubt is None:
        return told
    return words.WATCH_IN_DOUBT.format(told=told, doubt=finding.doubt.rstrip("."))


def _named(label: str, titles: Sequence[str]) -> str:
    if len(titles) == 1:
        return words.WATCH_NEW_ONE.format(label=label, title=titles[0])
    lines = [f"- {title}" for title in titles[:_NAMED_MAX]]
    if len(titles) > _NAMED_MAX:
        lines.append(words.WATCH_NEW_MORE.format(count=len(titles) - _NAMED_MAX))
    return words.WATCH_NEW_SEVERAL.format(label=label, titles="\n".join(lines))


def _as_event(watch: TaskWatch, finding: Finding, told: str) -> dict[str, object]:
    """Return a finding as the run that works on it reads it."""
    event: dict[str, object] = {"watch": watch.sentence, "change": told}
    if finding.entries:
        event["items"] = [
            {"title": entry.title, "url": entry.link, "beside": entry.detail}
            for entry in finding.entries
        ]
    return event


async def _write_down(
    task: TaskDocument,
    trigger: TaskTriggerDocument,
    told: str,
    now: datetime,
    *,
    delivery: TaskDelivery | None = TaskDelivery.NOW,
) -> TaskRunDocument:
    """Keep what a watch had to say among the task's runs, as one that is over."""
    state_changed(task.user_id)
    return await task_run_repository.create(
        TaskRunDocument(
            id=new_object_id(),
            user_id=task.user_id,
            task_id=task.id,
            trigger_id=trigger.id,
            cause=RunCause.WATCH,
            status="success",
            started_at=now,
            begun_at=now,
            completed_at=now,
            changed_something=False,
            summary=clip_text(told, TASK_RUN_SUMMARY_MAX_CHARS),
            delivery=None if delivery is None else task.delivery,
            run_mode=RunMode.SYSTEM,
        )
    )


async def _owe(task: TaskDocument, about: str, told: str, url: str | None) -> None:
    """Owe the user a message, with the page it was seen on; it is sent once however often it is tried."""
    message = told if url is None else f"{told}\n{url}"
    owed = TaskMessage(
        user_id=task.user_id,
        task_id=task.id,
        about=f"watch:{about}",
        message=message,
        message_class=ProactiveMessageClass.ROUTINE,
        trigger_type=TriggerType.TODO_TRIGGER,
    )
    await owe_result(task, [message], owed)


async def _start_work(
    trigger: TaskTriggerDocument, payload: dict[str, object], key: str, now: datetime
) -> None:
    """Keep what a watch saw for a run of its own."""
    await task_event_repository.receive(
        TaskEventDocument(
            id=new_object_id(),
            user_id=trigger.user_id,
            trigger_id=trigger.id,
            task_id=trigger.task_id,
            event_key=key,
            payload=payload,
            received_at=now,
            ready_at=now,
        )
    )


@unit_of_work
async def _count(
    task: TaskDocument,
    trigger: TaskTriggerDocument,
    now: datetime,
    *,
    is_over: bool,
    has_work: bool,
) -> None:
    """Count one thing told; end the watch once that was the last, and its task when nothing is left to do."""
    fires = trigger.fire_count + 1
    is_spent = is_over or (trigger.max_fires is not None and fires >= trigger.max_fires)
    changes = TaskTriggerUpdate(fire_count=fires)
    if is_spent:
        changes = TaskTriggerUpdate(fire_count=fires, status=TriggerStatus.ENDED, next_fire_at=None)
    await task_trigger_repository.update(trigger.id, user_id=trigger.user_id, update=changes)
    if not is_spent or has_work or trigger.set_by is not TriggerSetter.USER:
        return
    left = (await task_trigger_repository.for_tasks(task.user_id, [task.id])).get(task.id, [])
    is_busy = await task_run_repository.live(task.id) is not None
    # An answer of theirs that no run has read yet is something left.
    is_waiting = await task_event_repository.is_anything_waiting(task.id)
    if has_nothing_left(left) and not is_busy and not is_waiting:
        await close(task, TaskCompleter.GAIA, now)
