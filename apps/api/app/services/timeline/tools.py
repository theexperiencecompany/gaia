"""Tool calls that did not work. One that worked is in the chat already, so it gets no entry."""

import re

from app.constants.timeline import Kind, Why
from app.db.timeline_context import current_cause, who_acted
from app.models.execute_models import DispatchError, DispatchErrorKind
from app.models.timeline_models import Attempt, Outcome, failed, refused, unconfirmed
from app.services.timeline.failure import why_status, without_secrets
from app.services.timeline.writer import tell
from app.utils.errors import IntegrationNotConnectedError
from shared.py.ids import new_object_id

#: An HTTP status, only where the words say it is one: "status code 429", "HTTP/1.1 502", "error '403".
_STATUS = re.compile(
    r"(?i)\b(?:https?(?:/[\d.]+)?|status|code|\w*error)\b(?:\s+code)?\W{0,3}([45]\d{2})\b"
)
_WORDS: tuple[tuple[re.Pattern[str], Why], ...] = (
    (
        re.compile(r"(?i)invalid_grant|token (has )?(expired|revoked)|re-?authenti"),
        Why.SIGN_IN_EXPIRED,
    ),
    (re.compile(r"(?i)rate.?limit|too many requests|quota"), Why.LIMIT_REACHED),
    (re.compile(r"(?i)timed? ?out"), Why.TIMED_OUT),
    (re.compile(r"(?i)permission|forbidden|not authori[sz]ed|insufficient scope"), Why.NOT_ALLOWED),
    (re.compile(r"(?i)not connected|no connected account"), Why.NOT_CONNECTED),
    (
        re.compile(
            r"(?i)unavailable|unreachable|connection (refused|reset)|could not be \w+ just now"
        ),
        Why.SERVICE_DOWN,
    ),
    (re.compile(r"(?i)not found|does not exist|invalid|required|validation"), Why.BAD_INPUT),
)
_REFUSED_BY_US: dict[DispatchErrorKind, Why] = {
    DispatchErrorKind.UNKNOWN_TOOL: Why.BAD_INPUT,
    DispatchErrorKind.INVALID_ARGS: Why.BAD_INPUT,
    DispatchErrorKind.INTERNAL_TOOL: Why.NOT_ALLOWED,
    DispatchErrorKind.OUT_OF_SCOPE: Why.NOT_ALLOWED,
    DispatchErrorKind.READ_ONLY: Why.NOT_ALLOWED,
    DispatchErrorKind.NOT_EXPOSED: Why.NOT_ALLOWED,
    DispatchErrorKind.NOT_CONNECTED: Why.NOT_CONNECTED,
    DispatchErrorKind.UNKNOWN_ACCOUNT: Why.BAD_INPUT,
    DispatchErrorKind.ACCOUNT_EXPIRED: Why.SIGN_IN_EXPIRED,
    DispatchErrorKind.IDEMPOTENCY_KEY_REUSED: Why.DUPLICATE,
    DispatchErrorKind.APPROVAL_PENDING: Why.AWAITING_ANSWER,
    DispatchErrorKind.APPROVAL_DENIED: Why.DENIED,
    DispatchErrorKind.APPROVAL_EXPIRED: Why.NEVER_ANSWERED,
    DispatchErrorKind.APP_DISCONNECTED: Why.NOT_CONNECTED,
}
#: The call may have landed: only its answer was lost.
_UNKNOWN_EFFECT: dict[DispatchErrorKind, Why] = {
    DispatchErrorKind.TIMEOUT: Why.TIMED_OUT,
    DispatchErrorKind.INTERRUPTED: Why.SERVER_RESTARTED,
    DispatchErrorKind.APPROVAL_NOT_RUN: Why.OUR_ERROR,
}


def why_said(message: str) -> Outcome:
    """Return the outcome of a call whose service answered with an error in its own words."""
    words = without_secrets(message)
    if status := _STATUS.search(message):
        return failed(why_status(int(status.group(1))), words, code=status.group(1))
    for pattern, why in _WORDS:
        if pattern.search(message):
            return failed(why, words)
    return failed(Why.UNKNOWN, words)


def _refusal(error: DispatchError) -> Outcome:
    if error.kind in _UNKNOWN_EFFECT:
        return unconfirmed(_UNKNOWN_EFFECT[error.kind], without_secrets(error.detail))
    return refused(_REFUSED_BY_US[error.kind], kind=error.kind.value)


async def record_refused_call(user_id: str, tool_name: str, error: DispatchError) -> None:
    """Tell the timeline about a call that was turned down before, or cut off while, it ran."""
    await _told(user_id, tool_name, _refusal(error))


async def record_failed_call(user_id: str, tool_name: str, error: Exception | str) -> None:
    """Tell the timeline about a call that ran and failed, by raising or by saying so in its answer."""
    if isinstance(error, IntegrationNotConnectedError):
        why = Why.SIGN_IN_EXPIRED if error.grant_died else Why.NOT_CONNECTED
        await _told(user_id, tool_name, refused(why, app=error.integration_id))
        return
    await _told(
        user_id,
        tool_name,
        why_said(error if isinstance(error, str) else f"{type(error).__name__}: {error}"),
    )


async def _told(user_id: str, tool_name: str, outcome: Outcome) -> None:
    await tell(
        user_id,
        Attempt(
            what=Kind.TOOL_CALLED,
            key=f"{Kind.TOOL_CALLED}:{new_object_id()}",
            who=who_acted(),
            on_id=tool_name,
            on_name=tool_name,
            cause=current_cause(),
        ),
        outcome,
    )
