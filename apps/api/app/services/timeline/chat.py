"""What a conversation's log tells the timeline: each message answered or not, each reply sent, each run of work.

Called by the log for every entry it stores, in the same transaction, so a conversation has no
history the timeline lacks. Message text stays in the log; an entry names the conversation and seq.
"""

from datetime import UTC, datetime, timedelta

from app.constants.chat import BOT_CONVERSATION_SOURCES, ConversationSource
from app.constants.timeline import (
    MESSAGE_MAY_TAKE_SECONDS,
    REPLY_MAY_TAKE_SECONDS,
    WORK_MAY_TAKE_SECONDS,
    Kind,
    Result,
    Who,
    Why,
)
from app.db.repositories.timeline_entries import timeline_entries_repository
from app.db.timeline_context import caused_by, current_cause, who_started
from app.db.unit_of_work import unit_of_work
from app.models.conversation_log_models import (
    Entry,
    LoggedEntry,
    Notice,
    ReplySettled,
    TodoWoke,
    UserMessage,
    WorkFinished,
    WorkflowFired,
    WorkOutcome,
    WorkStarted,
    work_entry_id,
)
from app.models.timeline_models import Attempt, Outcome, done, failed, nothing
from app.schemas.delivery_failures import DeliveryFailure
from app.services.timeline.failure import without_secrets
from app.services.timeline.writer import end, start, tell
from shared.py.conversation_wire import FailureReason, ReplyOutcome

_REPLY_FAILURES: dict[FailureReason, Why] = {
    FailureReason.MODEL_ERROR: Why.MODEL_FAILED,
    FailureReason.STEP_LIMIT: Why.LIMIT_REACHED,
    FailureReason.SERVER_RESTART: Why.SERVER_RESTARTED,
}
#: Why a chat app would not take a message, from the bots' own closed list of reasons.
_DELIVERY_FAILURES: dict[str, Why] = {
    "account_not_linked": Why.NOT_CONNECTED,
    "bot_api_key_invalid": Why.OUR_ERROR,
    "unauthorized": Why.NOT_ALLOWED,
    "plan_required": Why.OUR_ERROR,
    "maintenance": Why.SERVICE_DOWN,
    "not_found": Why.BAD_INPUT,
    "rate_limited": Why.LIMIT_REACHED,
    "allowance_used_up": Why.LIMIT_REACHED,
    "destination_not_found": Why.NOT_CONNECTED,
    "destination_blocked": Why.SERVICE_REJECTED,
    "client_error": Why.SERVICE_REJECTED,
    "server_error": Why.SERVICE_DOWN,
    "timeout": Why.TIMED_OUT,
    "backend_unreachable": Why.OUR_ERROR,
    "envelope_rejected": Why.OUR_ERROR,
    "file_too_large": Why.TOO_LARGE,
}


def log_key(entry_id: str) -> str:
    """Return the key of what a conversation log entry started."""
    return f"log:{entry_id}"


def run_key(execution_id: str) -> str:
    """Return the key of a workflow's run, as its table's trigger writes it."""
    return f"workflow.ran:{execution_id}"


def cause_of(entry: Entry) -> str | None:
    """Return the key of what a waking log entry is, for the work that answers it."""
    match entry:
        case UserMessage() | TodoWoke():
            return log_key(entry.id)
        case WorkflowFired(run=run):
            return run_key(run.execution_id)
        case WorkFinished(task_id=task_id):
            return log_key(work_entry_id(task_id))
        case _:
            return None


async def record_logged(
    conversation_id: str, user_id: str, source: ConversationSource, logged: LoggedEntry
) -> None:
    """Tell the timeline what a stored log entry started or ended."""
    match logged.entry:
        case UserMessage(imported=False, first_contact=False) as message:
            about = {"seq": logged.seq, "surface": message.surface.value}
            await start(
                user_id,
                Attempt(
                    what=Kind.MESSAGE_ANSWERED,
                    key=log_key(message.id),
                    who=Who.USER,
                    on_id=conversation_id,
                    on_name=message.surface.value,
                    ends_by=_in(MESSAGE_MAY_TAKE_SECONDS),
                    about=about,
                ),
            )
        case ReplySettled(imported=False) as settled:
            await _settled(conversation_id, user_id, source, logged, settled)
        case Notice() as notice:
            await _sent(conversation_id, user_id, source, logged.seq, notice)
        case WorkStarted() as work:
            asked = work.answers[0] if work.answers else None
            await start(
                user_id,
                Attempt(
                    what=Kind.WORK_RAN,
                    key=log_key(work.id),
                    who=Who.GAIA,
                    on_id=conversation_id,
                    cause=current_cause() or (log_key(asked) if asked else None),
                    ends_by=_in(WORK_MAY_TAKE_SECONDS),
                    about={"seq": logged.seq},
                ),
            )
        case WorkFinished() as work:
            key = log_key(work_entry_id(work.task_id))
            await end(user_id, Kind.WORK_RAN, key, _work_outcome(work))
        case TodoWoke(run=run) as woke:
            await start(
                user_id,
                Attempt(
                    what=Kind.TODO_RAN,
                    key=log_key(woke.id),
                    who=who_started(),
                    on_id=run.todo_id,
                    on_name=run.title,
                    cause=current_cause(),
                    ends_by=_in(WORK_MAY_TAKE_SECONDS),
                    about={"conversation_id": conversation_id, "woken_by": run.wake.kind.value},
                ),
            )
        case _:  # pragma: no mutate
            pass  # pragma: no mutate


def _in(seconds: int) -> datetime:
    return datetime.now(UTC) + timedelta(seconds=seconds)


@unit_of_work
async def _settled(
    conversation_id: str,
    user_id: str,
    source: ConversationSource,
    logged: LoggedEntry,
    settled: ReplySettled,
) -> None:
    """End each message the reply answered, and open the sending of a reply a chat app has to show."""
    match settled.outcome:
        case ReplyOutcome.INTERIM:
            return
        case ReplyOutcome.ANSWERED | ReplyOutcome.TRUNCATED:
            outcome = done()
        case ReplyOutcome.STOPPED:
            outcome = nothing(Why.STOPPED_BY_USER)
        case ReplyOutcome.SILENT:
            outcome = nothing(Why.NOTHING_NEW)
        case ReplyOutcome.FAILED:
            reason = settled.failure or FailureReason.MODEL_ERROR
            outcome = failed(_REPLY_FAILURES[reason], code=reason.value)
    for answered in settled.answers:
        await end(user_id, Kind.MESSAGE_ANSWERED, log_key(answered), outcome)
    # In GAIA's own apps a reply to the chat is on the screen, and its message already says it was
    # answered; one a job is waiting on is still told, because it is that job's proof.
    answers = [log_key(answered) for answered in settled.answers]
    cause = current_cause() or (answers[-1] if answers else None)
    in_plain_sight = source not in BOT_CONVERSATION_SOURCES and cause in answers
    if settled.outcome is ReplyOutcome.ANSWERED and not in_plain_sight:
        with caused_by(cause):
            await _sent(conversation_id, user_id, source, logged.seq, settled)


async def _sent(
    conversation_id: str,
    user_id: str,
    source: ConversationSource,
    seq: int,
    message: Notice | ReplySettled,
) -> None:
    """Open the sending of a message: a chat app says when it shows, GAIA's own apps show it at once."""
    origin = message.origin if isinstance(message, Notice) else "reply"
    attempt = Attempt(
        what=Kind.MESSAGE_SENT,
        key=f"{Kind.MESSAGE_SENT}:{conversation_id}:{message.id}",
        who=Who.GAIA,
        on_id=conversation_id,
        on_name=source.value,
        cause=current_cause(),
        ends_by=_in(REPLY_MAY_TAKE_SECONDS),
        about={"seq": seq, "origin": origin},
    )
    if source in BOT_CONVERSATION_SOURCES:
        await start(user_id, attempt)
    else:
        await tell(user_id, attempt, done())


def _work_outcome(work: WorkFinished) -> Outcome:
    match work.outcome:
        case WorkOutcome.DONE if work.nothing_for_user:
            return nothing(Why.NOTHING_NEW)
        case WorkOutcome.DONE:
            return done(waits_for_user=True) if work.awaits_decision else done()
        case WorkOutcome.FAILED:
            return failed(Why.MODEL_FAILED, without_secrets(work.report))
        case WorkOutcome.CANCELLED if work.interrupted:
            return Outcome(Result.DIED, Why.SERVER_RESTARTED)
        case WorkOutcome.CANCELLED:
            return nothing(Why.STOPPED_BY_USER)
        case WorkOutcome.LOST:
            return Outcome(Result.DIED, Why.LOST)


async def record_delivered(conversation_id: str, through_seq: int) -> None:
    """End the messages a chat app has now shown."""
    await timeline_entries_repository.end_delivered(conversation_id, through_seq)


async def record_undelivered(failure: DeliveryFailure) -> None:
    """End as failed the message a chat app would not take, with the app's own code and words.

    An app may refuse a message it first accepted, so the newest one is failed even when it was done.
    """
    if failure.destination_id is None or failure.is_channel:
        return
    words = failure.error_message
    await timeline_entries_repository.fail_newest_message(
        failure.platform.value,
        failure.destination_id,
        failed(
            _DELIVERY_FAILURES.get(failure.reason, Why.UNKNOWN),
            without_secrets(words) if words else None,
            code=failure.error_code or failure.reason,
        ),
    )
