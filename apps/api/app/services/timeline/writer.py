"""Writing the entries of work that has no row of its own. Losing an entry never stops the work it is about."""

from datetime import datetime

from app.constants.timeline import Kind, Result, Why
from app.db.repositories.errors import RepositoryError
from app.db.repositories.timeline_entries import timeline_entries_repository
from app.models.timeline_models import Attempt, Outcome, TimelineEntry
from shared.py.wide_events import log


def _report_lost(what: str, error: RepositoryError) -> None:
    """Tell us a timeline write failed: it costs the entry, loudly, and not the user's work."""
    log.error("timeline entry lost", what=what, error=str(error))


def _report_unknown(what: str, outcome: Outcome) -> None:
    """Tell us about a failure no reason fits, so the list grows instead of the guesswork."""
    if outcome.why is Why.UNKNOWN:
        log.error(
            "timeline reason unknown", what=what, code=outcome.code, error=outcome.message or ""
        )


async def start(user_id: str, attempt: Attempt) -> None:
    """Write that the attempt started; the same key again is another try of it."""
    try:
        await timeline_entries_repository.start(user_id, attempt)
    except RepositoryError as error:
        _report_lost(attempt.what, error)


async def end(user_id: str, what: Kind, key: str, outcome: Outcome) -> None:
    """Write how the attempt known by key ended."""
    _report_unknown(what, outcome)
    try:
        await timeline_entries_repository.end(user_id, key, outcome)
    except RepositoryError as error:
        _report_lost(what, error)


async def postpone(user_id: str, key: str, ends_by: datetime, last: Outcome) -> None:
    """Keep the attempt open until ends_by, with what went wrong so far."""
    try:
        await timeline_entries_repository.postpone(user_id, key, ends_by, last)
    except RepositoryError as error:
        _report_lost(key, error)


async def end_open(user_id: str, what: Kind, on_id: str, outcome: Outcome) -> None:
    """Write how the one attempt of this kind running on this thing ended."""
    _report_unknown(what, outcome)
    try:
        await timeline_entries_repository.end_open(user_id, what, on_id, outcome)
    except RepositoryError as error:
        _report_lost(what, error)


async def tell(user_id: str, attempt: Attempt, outcome: Outcome) -> TimelineEntry | None:
    """Write something that already ended."""
    _report_unknown(attempt.what, outcome)
    try:
        return await timeline_entries_repository.tell(user_id, attempt, outcome)
    except RepositoryError as error:
        _report_lost(attempt.what, error)
        return None


async def proven(user_id: str, key: str, outcome: Outcome, proof: tuple[Kind, ...]) -> Outcome:
    """Return outcome, or that it is unconfirmed when it claims success and nothing it should have caused is there."""
    if outcome.result is not Result.DONE or not proof:
        return outcome
    try:
        caused = await timeline_entries_repository.caused(user_id, key, proof)
    except RepositoryError as error:
        _report_lost(key, error)
        return outcome
    if not caused:
        return Outcome(
            Result.UNCONFIRMED,
            about=outcome.about,
            message=f"it ended without an error, and no {' or '.join(proof)} followed",
        )
    return outcome
