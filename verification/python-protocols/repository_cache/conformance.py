"""Replay the cached-row model on the real notes repository, one Postgres or Redis step at a time.

Real: NotesRepository.update and get, the cached Postgres base, its scripts (fakeredis runs the
Lua), the unit of work, asyncpg and a migrated Postgres. A row's content is the save it came from.
"""

from harness.interleave import ConformanceError, Scheduler, follow
from harness.postgres import gated_postgres
from harness.stores import gated_redis
from harness.traces import Behaviour, Step

from app.db.repositories.notes import NotesRepository
from app.models.notes_models import NoteDocument, NoteUpdate

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
NOTE_ID = "6812f0b3c9a14e2b7d5a91dd"
READER = "reader"
notes = NotesRepository()

#: The real operations each model action lets run, in order.
OPERATIONS = {
    "save": ("pg.update notes", "pg.commit"),
    "forget": ("redis.eval", "redis.incr"),
    "look": ("redis.get",),
    "read_version": ("redis.get",),
    "read_row": ("pg.select notes", "pg.commit"),
    "publish": ("redis.eval",),
}
#: Where the real reader is parked for each model phase.
READER_AT = {"version": "redis.get", "row": "pg.select notes", "publish": "redis.eval"}


async def replay(behaviour: Behaviour) -> None:
    """Drive the real repository through behaviour, checking the row and its cached copy after every step."""
    scheduler = Scheduler()
    saves = 0

    async with gated_postgres(scheduler) as db, gated_redis(scheduler) as redis:
        await db.execute("INSERT INTO users (id, email) VALUES ($1, 'note@gaia.dev')", USER_ID)
        await notes.create(NoteDocument(id=NOTE_ID, user_id=USER_ID, content="0", plaintext="0"))
        await notes.get(NOTE_ID, user_id=USER_ID)
        # The seed's own create counts as no save.
        await redis.delete(notes.cache_policy.version_key(USER_ID, NOTE_ID))

        async def take(step: Step) -> None:
            nonlocal saves
            actor = str(step.arguments[0]) if step.arguments else READER
            if step.action == "crash":
                await scheduler.crash(actor)
                return
            if step.action == "save":
                saves += 1
                update = NoteUpdate(content=str(saves), plaintext=str(saves))
                await scheduler.spawn(actor, notes.update(NOTE_ID, user_id=USER_ID, update=update))
            elif step.action == "look":
                await scheduler.spawn(actor, notes.get(NOTE_ID, user_id=USER_ID))
            for operation in OPERATIONS[step.action]:
                await scheduler.step(actor, operation)

        async def check(state: dict[str, object]) -> None:
            [stored] = await db.fetch("SELECT content FROM notes WHERE id = $1", NOTE_ID)
            raw = await redis.get(notes.cache_policy.entity_key(USER_ID, NOTE_ID))
            cached = -1 if raw is None else int(NoteDocument.model_validate_json(raw).content)
            _expect("row", state["row"], int(stored["content"]))
            _expect("cached copy", state["cached"], cached)
            phase = str(state["reader"])
            if phase in READER_AT:
                _expect("the reader's next step", READER_AT[phase], scheduler.at(READER))
            elif phase == "done":
                outcome = scheduler.outcome(READER)
                _expect("the reader returned a note", True, isinstance(outcome, NoteDocument))

        try:
            await follow(behaviour, take, check)
        finally:
            await scheduler.close()


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
