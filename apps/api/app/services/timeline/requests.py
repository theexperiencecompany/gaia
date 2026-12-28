"""What a user did in an app of GAIA's own that did not work: the web, desktop and phone clicks that failed.

One that worked is told by what it changed. An error a handler logged and carried on from is told
too, because the user was shown a success.
"""

from datetime import UTC, datetime
from http import HTTPStatus
from typing import override

from pydantic import BaseModel, ConfigDict, Field

from app.constants.timeline import Kind, Why
from app.db.timeline_context import current_cause, who_acted
from app.models.timeline_models import Attempt, Outcome, failed, refused, unconfirmed
from app.services.timeline.failure import without_secrets
from app.services.timeline.writer import tell
from shared.py.wide_events import current_event_fields

_WRITES = frozenset({"POST", "PUT", "PATCH", "DELETE"})
#: Refusals a user meets on any request; the rest only matter when they asked for a change.
_REFUSALS: dict[int, Why] = {
    HTTPStatus.PAYMENT_REQUIRED: Why.NO_PLAN,
    HTTPStatus.TOO_MANY_REQUESTS: Why.LIMIT_REACHED,
    HTTPStatus.FORBIDDEN: Why.NOT_ALLOWED,
}
_TIMEOUTS = frozenset({HTTPStatus.REQUEST_TIMEOUT, HTTPStatus.GATEWAY_TIMEOUT})
#: Signed out, or gone already: the app itself handles both.
_ORDINARY = frozenset({HTTPStatus.UNAUTHORIZED, HTTPStatus.NOT_FOUND, HTTPStatus.GONE})


class _LoggedError(BaseModel):
    """One error the request logged, as its wide event keeps it."""

    model_config = ConfigDict(extra="ignore")

    msg: str = ""
    error: str = ""

    @override
    def __str__(self) -> str:
        return ": ".join(part for part in (self.msg, self.error) if part)


class _Logged(BaseModel):
    """The errors on the current wide event."""

    model_config = ConfigDict(extra="ignore")

    errors: list[_LoggedError] = Field(default_factory=list)


def errors_logged() -> list[str]:
    """Return what the request or job running now has logged as an error, with secrets struck out."""
    logged = _Logged.model_validate(dict(current_event_fields()))
    return [without_secrets(str(error)) for error in logged.errors]


def _outcome(method: str, status: int) -> Outcome | None:
    """Return how a request the user made went wrong, or None when nothing did."""
    errors = errors_logged()
    first = errors[0] if errors else None
    code = str(status)
    if status in _REFUSALS:
        return refused(_REFUSALS[status], status=status)
    if status in _TIMEOUTS:
        return failed(Why.TIMED_OUT, first, code=code)
    if status >= HTTPStatus.INTERNAL_SERVER_ERROR:
        return failed(Why.OUR_ERROR, first, code=code)
    if status >= HTTPStatus.BAD_REQUEST:
        asked_for_a_change = method in _WRITES and status not in _ORDINARY
        return failed(Why.BAD_INPUT, first, code=code) if asked_for_a_change else None
    return unconfirmed(Why.OUR_ERROR, first) if first and method in _WRITES else None


async def record_request(user_id: str, method: str, route: str, name: str, status: int) -> None:
    """Tell the timeline about a request that failed; the same one again within the minute is another try."""
    outcome = _outcome(method, status)
    if outcome is None:
        return
    asked = f"{method} {route}"
    minute = datetime.now(UTC).strftime("%Y%m%d%H%M")
    await tell(
        user_id,
        Attempt(
            what=Kind.REQUEST_MADE,
            key=f"{Kind.REQUEST_MADE}:{asked}:{minute}",
            who=who_acted(),
            on_id=asked,
            on_name=name,
            cause=current_cause(),
        ),
        outcome,
    )
