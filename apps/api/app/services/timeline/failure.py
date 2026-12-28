"""Why an error happened, on the timeline's own list, with the error's own words kept beside it."""

from collections.abc import Mapping
from http import HTTPStatus
import re

import httpx

from app.constants.timeline import Why
from app.models.timeline_models import Outcome, failed

_BY_STATUS: Mapping[int, Why] = {
    HTTPStatus.UNAUTHORIZED: Why.SIGN_IN_EXPIRED,
    HTTPStatus.FORBIDDEN: Why.NOT_ALLOWED,
    HTTPStatus.REQUEST_TIMEOUT: Why.TIMED_OUT,
    HTTPStatus.REQUEST_ENTITY_TOO_LARGE: Why.TOO_LARGE,
    HTTPStatus.TOO_MANY_REQUESTS: Why.LIMIT_REACHED,
    HTTPStatus.BAD_REQUEST: Why.BAD_INPUT,
    HTTPStatus.UNPROCESSABLE_ENTITY: Why.BAD_INPUT,
}
#: What a log or an error message must never carry on: a bearer token, a key in a URL, a long opaque string.
_LABELLED_SECRET = re.compile(
    r"(?i)(bearer\s+)\S+"
    r"|((?:api[_-]?key|token|secret|password|signature|authorization)[\"']?\s*[=:]\s*[\"']?)(?:(?:bearer|basic)\s+)?[^\s\"'&,}]+"
    r"|\b(?:sk|pk|rk|re|ghp|gho|xox[abps])_?[-_][A-Za-z0-9_\-]{8,}"
)
_LONG_OPAQUE = re.compile(r"\b[A-Za-z0-9_\-]{40,}\b")


def without_labelled_secrets(text: str) -> str:
    """Return text with what is named as a credential, or is shaped as a known one, struck out."""
    return _LABELLED_SECRET.sub(
        lambda found: f"{found.group(1) or found.group(2) or ''}[hidden]", text
    )


def without_secrets(message: str) -> str:
    """Return an error message with anything that could be a credential struck out, long opaque words included."""
    return _LONG_OPAQUE.sub("[hidden]", without_labelled_secrets(message))


def why_status(status: int) -> Why:
    """Return why an answer with this HTTP status failed."""
    if status in _BY_STATUS:
        return _BY_STATUS[status]
    if status >= HTTPStatus.INTERNAL_SERVER_ERROR:
        return Why.SERVICE_DOWN
    return Why.SERVICE_REJECTED if status >= HTTPStatus.BAD_REQUEST else Why.UNKNOWN


def failure_of(error: BaseException) -> Outcome:
    """Return the outcome of work that raised error."""
    words = without_secrets(f"{type(error).__name__}: {error}")
    match error:
        case httpx.HTTPStatusError():
            status = error.response.status_code
            return failed(why_status(status), words, code=str(status))
        case TimeoutError() | httpx.TimeoutException():
            return failed(Why.TIMED_OUT, words)
        case httpx.TransportError() | ConnectionError():
            return failed(Why.SERVICE_DOWN, words)
        case _:
            return failed(Why.OUR_ERROR, words)
