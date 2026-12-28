"""Why a tool call failed, read from the words a service answers with."""

import pytest

from app.constants.timeline import Why
from app.services.timeline.tools import why_said


@pytest.mark.parametrize(
    ("message", "why", "code"),
    [
        ("Client error '403 Forbidden' for url 'https://x.test'", Why.NOT_ALLOWED, "403"),
        ("HTTP/1.1 502 Bad Gateway", Why.SERVICE_DOWN, "502"),
        ("Request failed with status code 429", Why.LIMIT_REACHED, "429"),
        ("APIError: 401 invalid_grant", Why.SIGN_IN_EXPIRED, "401"),
        ("Error code: 400 - bad request", Why.BAD_INPUT, "400"),
        ("Event title is invalid: at most 500 characters", Why.BAD_INPUT, None),
        ("Could not book room 404 on that day", Why.UNKNOWN, None),
        ("Error: GAIA's code could not be read just now.", Why.SERVICE_DOWN, None),
        ("The service is temporarily unavailable", Why.SERVICE_DOWN, None),
        ("The token has expired", Why.SIGN_IN_EXPIRED, None),
        ("quota exceeded for this project", Why.LIMIT_REACHED, None),
    ],
)
def test_a_number_is_a_status_only_where_it_is_said_to_be_one(
    message: str, why: Why, code: str | None
) -> None:
    outcome = why_said(message)
    assert (outcome.why, outcome.code) == (why, code)
