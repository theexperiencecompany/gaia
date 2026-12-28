"""Why an error happened, and what is struck out of its words before anyone keeps them."""

import httpx
import pytest

from app.constants.timeline import Why
from app.models.timeline_models import Outcome, failed
from app.services.timeline.failure import (
    failure_of,
    why_status,
    without_labelled_secrets,
    without_secrets,
)

OPAQUE = "A1b2" * 10


@pytest.mark.parametrize(
    ("said", "kept"),
    [
        ("Authorization: Bearer abc.def", "Authorization: [hidden]"),
        ("sent Bearer abc.def twice", "sent Bearer [hidden] twice"),
        ("url?api_key=abc&x=1", "url?api_key=[hidden]&x=1"),
        ('{"password": "hunter2", "a": 1}', '{"password": "[hidden]", "a": 1}'),
        ("key sk_live_12345678 leaked", "key [hidden] leaked"),
        ("token bucket is empty", "token bucket is empty"),
        (f"id {OPAQUE}", f"id {OPAQUE}"),
    ],
)
def test_what_is_named_as_a_credential_is_struck_out(said: str, kept: str) -> None:
    assert without_labelled_secrets(said) == kept


def test_an_error_message_also_loses_long_opaque_words() -> None:
    assert without_secrets(f"id {OPAQUE} secret=x") == "id [hidden] secret=[hidden]"
    assert without_secrets(f"id {OPAQUE[:39]}") == f"id {OPAQUE[:39]}"


@pytest.mark.parametrize(
    ("status", "why"),
    [
        (399, Why.UNKNOWN),
        (400, Why.BAD_INPUT),
        (401, Why.SIGN_IN_EXPIRED),
        (402, Why.SERVICE_REJECTED),
        (403, Why.NOT_ALLOWED),
        (408, Why.TIMED_OUT),
        (413, Why.TOO_LARGE),
        (422, Why.BAD_INPUT),
        (429, Why.LIMIT_REACHED),
        (499, Why.SERVICE_REJECTED),
        (500, Why.SERVICE_DOWN),
        (503, Why.SERVICE_DOWN),
    ],
)
def test_every_status_has_a_reason(status: int, why: Why) -> None:
    assert why_status(status) is why


def _answered(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://x.test")
    return httpx.HTTPStatusError(
        "no token=abc", request=request, response=httpx.Response(status, request=request)
    )


@pytest.mark.parametrize(
    ("error", "outcome"),
    [
        (
            _answered(403),
            failed(Why.NOT_ALLOWED, "HTTPStatusError: no token=[hidden]", code="403"),
        ),
        (TimeoutError("slow"), failed(Why.TIMED_OUT, "TimeoutError: slow")),
        (httpx.ReadTimeout("slow"), failed(Why.TIMED_OUT, "ReadTimeout: slow")),
        (httpx.ConnectError("down"), failed(Why.SERVICE_DOWN, "ConnectError: down")),
        (ConnectionResetError("cut"), failed(Why.SERVICE_DOWN, "ConnectionResetError: cut")),
        (KeyError("x"), failed(Why.OUR_ERROR, "KeyError: 'x'")),
    ],
)
def test_every_kind_of_error_has_a_reason_and_keeps_its_words(
    error: Exception, outcome: Outcome
) -> None:
    assert failure_of(error) == outcome
