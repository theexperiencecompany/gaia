"""What a background job or an outbox effect tells the timeline, declared where it is registered.

Work names the entry a job writes and what proves it did what it says; its function returns an
Outcome. NotRecorded says why nobody would miss it. The job envelope (app.workers.task_envelope) and the
outbox drain ask for one of the two and do the rest: open the entry first, end it however it ends.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, ConfigDict

from app.constants.timeline import Kind, Who
from app.db.postgresql import Base
from app.db.repositories.timeline_entries import timeline_entries_repository
from app.db.timeline_context import who_started
from app.db.timeline_rules import Records
from app.models.timeline_models import Attempt, Outcome
from app.services.timeline.failure import failure_of
from app.services.timeline.writer import end, postpone, proven, start

_USER_ID = "user_id"


@dataclass(frozen=True)
class NoProof:
    """The job's own word is all there is, and why nothing better exists."""

    reason: str


@dataclass(frozen=True)
class Work:
    """The entry a job writes: what it does, on which stored thing, and the kinds of entry that prove it."""

    what: Kind
    proof: tuple[Kind, ...] | NoProof
    #: The table the job's <noun>_id argument names a row of; its owner and name are read from there.
    on: type[Base] | None = None

    @property
    def proof_kinds(self) -> tuple[Kind, ...]:
        """The kinds one of which must follow the job."""
        return () if isinstance(self.proof, NoProof) else self.proof


@dataclass(frozen=True)
class WorkAttempt:
    """One run of declared work: what tells it from every other run, who began it, and how long it may take."""

    #: Unique to the run and the same on each of its retries.
    run: str
    who: Who
    cause: str | None
    timeout_seconds: float
    due_at: datetime | None = None


class _ArqJob(BaseModel):
    """What ARQ's context says of the job being run; score is when it was due, in milliseconds."""

    model_config = ConfigDict(extra="ignore")

    job_id: str | None = None
    enqueue_time: datetime | None = None
    score: int | None = None


def arq_attempt(
    ctx: Mapping[str, object], timeout_seconds: float, cause: str | None
) -> WorkAttempt | None:
    """Read ARQ's context as an attempt; None when the job was called directly, with none."""
    job = _ArqJob.model_validate(dict(ctx))
    if job.job_id is None or job.enqueue_time is None:
        return None
    return WorkAttempt(
        # The job id alone repeats: some jobs reuse one id per user for every run.
        run=f"{job.job_id}:{int(job.enqueue_time.timestamp() * 1000)}",
        who=who_started(),
        cause=cause,
        timeout_seconds=timeout_seconds,
        due_at=None if job.score is None else datetime.fromtimestamp(job.score / 1000, UTC),
    )


@dataclass(frozen=True)
class OpenJob:
    """A job whose entry is open: whose it is and what it is known by."""

    user_id: str
    key: str
    work: Work
    timeout_seconds: float

    async def end(self, outcome: Outcome, *, errors: Sequence[str] = ()) -> None:
        """End the entry, as unconfirmed when it claims a success nothing shows.

        errors are what the job logged and carried on from; the user is told of them all the same.
        """
        shown = await proven(self.user_id, self.key, outcome, self.work.proof_kinds)
        if errors and shown.message is None:
            shown = replace(shown, message=errors[0])
        await end(self.user_id, self.work.what, self.key, shown)

    async def retry(self, cause: BaseException, after: timedelta) -> None:
        """Keep the entry open for the next try, with what went wrong on this one."""
        ends_by = datetime.now(UTC) + after + timedelta(seconds=self.timeout_seconds)
        await postpone(self.user_id, self.key, ends_by, failure_of(cause))


def _user_of(value: object) -> str | None:
    """Return the user a job's payload is for: its user_id, or that of what it carries."""
    if not isinstance(value, BaseModel):
        return None
    owner = getattr(value, _USER_ID, None)
    if isinstance(owner, str):
        return owner
    nested = (_user_of(getattr(value, name)) for name in type(value).model_fields)
    return next((user_id for user_id in nested if user_id is not None), None)


async def open_work(
    work: Work, arguments: Mapping[str, object], attempt: WorkAttempt, *, user_id: str | None = None
) -> OpenJob | None:
    """Write that the work started; None when it is for nobody, so there is nobody to tell.

    Its user is the thing it is on's owner, else user_id, else the one its arguments name.
    """
    owner = user_id or arguments.get(_USER_ID)
    on_id = on_name = None
    if work.on is not None and isinstance(work.on.timeline, Records):
        on_id = arguments.get(f"{work.on.timeline.noun}_id")
        thing = (
            await timeline_entries_repository.told_as(work.on, on_id)
            if isinstance(on_id, str)
            else None
        )
        if thing is not None:
            owner, on_name = thing.user_id, thing.name
    if not isinstance(owner, str):
        payloads = (_user_of(value) for value in arguments.values())
        owner = next((found for found in payloads if found is not None), None)
    if owner is None:
        return None
    key = f"{work.what}:{attempt.run}"
    await start(
        owner,
        Attempt(
            what=work.what,
            key=key,
            who=attempt.who,
            on_id=on_id if isinstance(on_id, str) else None,
            on_name=on_name,
            cause=attempt.cause,
            due_at=attempt.due_at,
            ends_by=datetime.now(UTC) + timedelta(seconds=attempt.timeout_seconds),
        ),
    )
    return OpenJob(owner, key, work, attempt.timeout_seconds)
