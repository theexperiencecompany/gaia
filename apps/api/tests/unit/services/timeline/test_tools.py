"""A tool call that failed or was turned down: why, read from its error, and the entry it leaves."""

from collections.abc import Iterator
from unittest.mock import patch

import pytest

from app.constants.timeline import Kind, Who, Why
from app.db.timeline_context import caused_by
from app.models.execute_models import DispatchError, DispatchErrorKind
from app.models.timeline_models import Attempt, Outcome, failed, refused, unconfirmed
from app.services.timeline import tools
from app.services.timeline.tools import why_said
from app.utils.errors import IntegrationNotConnectedError
from tests.unit.services.timeline.doors import Call, calls_to_writer

USER, TOOL = "507f1f77bcf86cd799439011", "GMAIL_SEND_EMAIL"
CALLED = Attempt(
    what=Kind.TOOL_CALLED,
    key="tool.called:id1",
    who=Who.GAIA,
    on_id=TOOL,
    on_name=TOOL,
    cause="log:m1",
)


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


def test_a_failed_call_keeps_the_services_words_without_its_secrets() -> None:
    assert why_said("HTTP 500: token=abc") == failed(
        Why.SERVICE_DOWN, "HTTP 500: token=[hidden]", code="500"
    )
    assert why_said("quota used, key=1 api_key=abc") == failed(
        Why.LIMIT_REACHED, "quota used, key=1 api_key=[hidden]"
    )
    assert why_said("odd password=abc") == failed(Why.UNKNOWN, "odd password=[hidden]")


@pytest.fixture
def told() -> Iterator[list[Call]]:
    with (
        calls_to_writer(tools) as calls,
        caused_by("log:m1"),
        patch.object(tools, "who_acted", return_value=Who.GAIA),
        patch.object(tools, "new_object_id", return_value="id1"),
    ):
        yield calls


@pytest.mark.parametrize(
    ("error", "ended"),
    [
        ("the quota is used up", failed(Why.LIMIT_REACHED, "the quota is used up")),
        (ValueError("odd"), failed(Why.UNKNOWN, "ValueError: odd")),
        (
            IntegrationNotConnectedError(
                integration_id="gmail", integration_name="Gmail", why="gone", grant_died=True
            ),
            refused(Why.SIGN_IN_EXPIRED, app="gmail"),
        ),
        (
            IntegrationNotConnectedError(
                integration_id="gmail", integration_name="Gmail", why="never was"
            ),
            refused(Why.NOT_CONNECTED, app="gmail"),
        ),
    ],
)
async def test_a_call_that_failed_leaves_one_entry_on_its_tool(
    told: list[Call], error: Exception | str, ended: Outcome
) -> None:
    await tools.record_failed_call(USER, TOOL, error)
    assert told == [("tell", (USER, CALLED, ended))]


@pytest.mark.parametrize("kind", list(DispatchErrorKind))
async def test_every_way_a_call_is_turned_down_is_told_and_one_cut_off_is_never_called_a_no(
    told: list[Call], kind: DispatchErrorKind
) -> None:
    lost_answer = {
        DispatchErrorKind.TIMEOUT: Why.TIMED_OUT,
        DispatchErrorKind.INTERRUPTED: Why.SERVER_RESTARTED,
        DispatchErrorKind.APPROVAL_NOT_RUN: Why.OUR_ERROR,
    }
    await tools.record_refused_call(
        USER, TOOL, DispatchError(kind=kind, detail="cut off token=abc", hint="")
    )
    [(door, (user_id, attempt, ended))] = told
    assert (door, user_id, attempt) == ("tell", USER, CALLED)
    if kind in lost_answer:
        assert ended == unconfirmed(lost_answer[kind], "cut off token=[hidden]")
    else:
        assert ended == refused(tools._REFUSED_BY_US[kind], kind=kind.value)
