"""What a failed request leaves on the user's timeline, through the real middleware around real handlers."""

from collections.abc import AsyncGenerator
from typing import override

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from httpx import ASGITransport, AsyncClient
import pytest
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
import time_machine

from app.api.v1.middleware.logging import LoggingMiddleware
from app.api.v1.middleware.timeline import TimelineMiddleware
from app.api.v1.middleware.unhandled_exception import UnhandledExceptionMiddleware
from app.constants.timeline import Kind, Result, Why
from shared.py.wide_events import log
from tests._harness.timeline import RecordedTimeline
from tests.conftest import FAKE_USER

pytestmark = pytest.mark.unit

ANONYMOUS = {"x-anonymous": "1"}


class _SignedIn(BaseHTTPMiddleware):
    @override
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if "x-anonymous" not in request.headers:
            request.state.user = FAKE_USER
        return await call_next(request)


router = APIRouter()


@router.api_route("/answers/{status}", methods=["GET", "POST"], summary="Save a reminder")
async def answers(status: int) -> dict[str, bool]:
    if status >= 400:
        raise HTTPException(status, "no")
    return {"ok": True}


@router.post("/crashes", summary="Save a reminder")
async def crashes() -> None:
    raise RuntimeError("the database went away")


@router.api_route("/half", methods=["GET", "POST"], summary="Connect an app")
async def half() -> dict[str, bool]:
    log.error("webhook not registered", error="token=abcd1234secret rejected")
    return {"ok": True}


@pytest.fixture
async def client() -> AsyncGenerator[AsyncClient]:
    app = FastAPI()
    app.include_router(router)
    # The order of configure_middleware, innermost first.
    for middleware in (
        UnhandledExceptionMiddleware,
        TimelineMiddleware,
        _SignedIn,
        LoggingMiddleware,
    ):
        app.add_middleware(middleware)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as opened:
        yield opened


@pytest.mark.parametrize(
    ("method", "status", "result", "why"),
    [
        ("GET", 402, Result.REFUSED, Why.NO_PLAN),
        ("POST", 403, Result.REFUSED, Why.NOT_ALLOWED),
        ("POST", 429, Result.REFUSED, Why.LIMIT_REACHED),
        ("POST", 422, Result.FAILED, Why.BAD_INPUT),
        ("GET", 504, Result.FAILED, Why.TIMED_OUT),
        ("GET", 500, Result.FAILED, Why.OUR_ERROR),
    ],
)
async def test_what_the_user_did_not_get_is_told_with_the_reason(
    client: AsyncClient,
    timeline: RecordedTimeline,
    method: str,
    status: int,
    result: Result,
    why: Why,
) -> None:
    await client.request(method, f"/answers/{status}")
    [told] = timeline.of(Kind.REQUEST_MADE)
    assert told.outcome is not None
    assert (told.user_id, told.outcome.result, told.outcome.why) == (
        FAKE_USER.user_id,
        result,
        why,
    )
    assert (told.attempt.on_name, told.attempt.on_id) == (
        "Save a reminder",
        f"{method} /answers/{{status}}",
    )


@pytest.mark.parametrize(
    ("method", "status"), [("GET", 200), ("POST", 200), ("GET", 400), ("POST", 401), ("POST", 404)]
)
async def test_an_ordinary_answer_is_not_told(
    client: AsyncClient, timeline: RecordedTimeline, method: str, status: int
) -> None:
    await client.request(method, f"/answers/{status}")
    assert timeline.told == []


async def test_a_crash_is_told_as_the_500_the_user_saw(
    client: AsyncClient, timeline: RecordedTimeline
) -> None:
    assert (await client.post("/crashes")).status_code == 500
    [told] = timeline.of(Kind.REQUEST_MADE)
    assert told.outcome is not None
    assert (told.outcome.result, told.outcome.code) == (Result.FAILED, "500")
    assert "the database went away" in (told.outcome.message or "")


async def test_a_success_that_logged_an_error_is_unconfirmed_and_keeps_no_secret(
    client: AsyncClient, timeline: RecordedTimeline
) -> None:
    assert (await client.post("/half")).status_code == 200
    [told] = timeline.of(Kind.REQUEST_MADE)
    assert told.outcome is not None
    assert told.outcome.result is Result.UNCONFIRMED
    assert "webhook not registered" in (told.outcome.message or "")
    assert "abcd1234secret" not in (told.outcome.message or "")

    timeline.told.clear()
    await client.get("/half")
    assert timeline.told == []


async def test_nobody_signed_in_has_no_timeline(
    client: AsyncClient, timeline: RecordedTimeline
) -> None:
    await client.post("/answers/500", headers=ANONYMOUS)
    await client.post("/nowhere")
    assert timeline.told == []


async def test_the_same_failure_within_the_minute_is_one_entry(
    client: AsyncClient, timeline: RecordedTimeline
) -> None:
    with time_machine.travel("2026-12-28T10:00:05Z", tick=False) as clock:
        await client.post("/answers/500")
        clock.shift(30)
        await client.post("/answers/500")
        clock.shift(60)
        await client.post("/answers/500")
    first, again, later = (told.attempt.key for told in timeline.of(Kind.REQUEST_MADE))
    assert first == again != later
