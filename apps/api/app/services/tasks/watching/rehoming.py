"""Where a watch looks once the user says so, because it can't see the page it was made on."""

from datetime import UTC, datetime
import re
from typing import Final

from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.task_models import (
    TaskTriggerDocument,
    TaskTriggerUpdate,
    TaskWatch,
    WatchNote,
)
from app.schemas.tasks import WatchReadRequest
from app.services.tasks.errors import nothing_asked, rule_broken
from app.services.tasks.keeping_up import state_changed
from app.services.tasks.state import longest_blind
from app.services.tasks.watching.beginning import begin_watching
from app.services.tasks.watching.planning import read_sentence
from app.services.tasks.watching.telling import note_moved
from app.services.tasks.watching.timing import next_look, prove_by

#: A name with a dot and no space is an address: "lumen.example/jobs".
_ADDRESS: Final = re.compile(r"(https?://)?[^\s/]+\.[a-z]{2,}(/\S*)?", re.IGNORECASE)
_ON: Final = "{sentence} (look on {place})"
_ANOTHER_KIND: Final = "That page shows it another way, so make a new task for it"
_NOT_THERE: Final = "GAIA can't see it there either"


async def watch_elsewhere(user_id: str, task_id: str, where: str | None, timezone: str) -> None:
    """Have a watch that can't see its page read another: the one the user names, else the one GAIA found."""
    if where is None:
        await _watch_there(user_id, task_id)
    else:
        await _watch_where_they_say(user_id, task_id, where, timezone)


async def require_lost(user_id: str, task_id: str) -> None:
    """Raise unless the task has a watch that can't see its page."""
    await _out_of_sight(user_id, task_id)


async def _watch_there(user_id: str, task_id: str) -> None:
    """Have a watch read the other place GAIA found; raise when it offered none.

    It shows what was last read, so all that was seen stays seen and what came since is still told.
    """
    trigger, watch = await _out_of_sight(user_id, task_id)
    if watch.offer is None or watch.offer.source.pick is None:
        raise nothing_asked()
    kept = await task_trigger_repository.kept_of(trigger.id)
    source, now = watch.offer.source, datetime.now(UTC)
    memory = kept.memory.model_copy(update={"pick": source.pick})
    noted = WatchNote(source=source, memory=memory, prove_by=prove_by(watch, memory, now))
    await _move(trigger, noted, now)


async def _watch_where_they_say(user_id: str, task_id: str, where: str, timezone: str) -> None:
    """Have a watch read the page or site the user names, once GAIA saw there what it watches."""
    trigger, watch = await _out_of_sight(user_id, task_id)
    said = where.strip()
    address = _ADDRESS.fullmatch(said)
    asked = WatchReadRequest(
        sentence=watch.sentence if address else _ON.format(sentence=watch.sentence, place=said),
        url=None if address is None else said if address[1] else f"https://{said}",
    )
    read = await read_sentence(user_id, asked, timezone)
    if read.watch is None:
        raise rule_broken(read.trouble or read.question or _NOT_THERE)
    if read.watch.template is not watch.template:
        raise rule_broken(_ANOTHER_KIND)
    now = datetime.now(UTC)
    begun = await begin_watching(user_id, read.watch, now)
    # What the user chose is a fresh start: all it shows now was there before.
    noted = begun.noted.model_copy(
        update={"source": begun.watch.source, "every_minutes": begun.watch.every_minutes}
    )
    await _move(trigger, noted, now if begun.is_due_now else next_look(begun.watch, now))


async def _out_of_sight(user_id: str, task_id: str) -> tuple[TaskTriggerDocument, TaskWatch]:
    """Return the task's watch that can't see its page, the one longest lost; raise when it has none."""
    triggers = (await task_trigger_repository.for_tasks(user_id, [task_id])).get(task_id, [])
    lost = longest_blind(triggers)
    if lost is None:
        raise nothing_asked()
    return lost


@unit_of_work
async def _move(seen: TaskTriggerDocument, noted: WatchNote, next_at: datetime) -> None:
    """Point a watch at its new place and look there; raise when it found its own page again meanwhile."""
    task = await task_repository.lock(seen.task_id, user_id=seen.user_id)
    trigger = await task_trigger_repository.get(seen.id, user_id=seen.user_id)
    watch = trigger.watch if trigger is not None else None
    if task is None or not task.is_live or trigger is None or watch is None:
        raise nothing_asked()
    if watch.blind_since is None or noted.source is None:
        raise nothing_asked()
    sees_again = {
        "blind_reason": None,
        "blind_since": None,
        "blind_why": None,
        "blind_told_at": None,
        "offer": None,
    }
    await task_trigger_repository.note_check(trigger.id, noted.model_copy(update=sees_again))
    await task_trigger_repository.update(
        trigger.id, user_id=trigger.user_id, update=TaskTriggerUpdate(next_fire_at=next_at)
    )
    await note_moved(task, trigger, watch.source, noted.source, datetime.now(UTC))
    state_changed(task.user_id)
