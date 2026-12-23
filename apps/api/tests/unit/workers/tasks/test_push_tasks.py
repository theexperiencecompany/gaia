"""The push jobs against Expo's HTTP answers: retried while it is away, gone phones retired, refusals reported."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta
import json
from unittest.mock import AsyncMock, MagicMock, patch

from arq import Retry
import httpx
import pytest
import respx

from app.models.push_models import PushMessage
from app.workers.tasks.push_tasks import check_push_receipts, send_push
from tests.helpers import captured_wide_event

SEND_URL = "https://exp.host/--/api/v2/push/send"
RECEIPTS_URL = "https://exp.host/--/api/v2/push/getReceipts"
PHONE, TABLET, OLD_PHONE = (f"ExponentPushToken[{name}]" for name in ("a", "b", "c"))
MESSAGE = PushMessage(
    notification_id="n1",
    user_id="u1",
    title="Send this email?",
    body="To Priya Shah: Q3 deck",
    category_id="hil_approval",
    data={"approval_id": "ap_1"},
)
OK: dict[str, object] = {"status": "ok"}
GONE: dict[str, object] = {
    "status": "error",
    "message": "gone",
    "details": {"error": "DeviceNotRegistered"},
}
TOO_BIG: dict[str, object] = {
    "status": "error",
    "message": "over 4096 bytes",
    "details": {"error": "MessageTooBig"},
}
UNEXPLAINED: dict[str, object] = {"status": "error", "message": "no details"}
AWAY = [
    pytest.param(httpx.Response(503), id="down"),
    pytest.param(httpx.Response(429), id="rate-limited"),
    pytest.param(httpx.ConnectTimeout("slow"), id="unreachable"),
]


@dataclass
class World:
    """What the jobs touch: Expo, the user's phones, the job queue and the error log."""

    expo: respx.MockRouter
    phones: MagicMock
    enqueue: AsyncMock
    errors: MagicMock


@pytest.fixture
def world() -> Iterator[World]:
    phones = MagicMock(
        list_active_tokens=AsyncMock(return_value=[PHONE, TABLET]), deactivate=AsyncMock()
    )
    pool = MagicMock(enqueue_job=AsyncMock())
    with (
        respx.mock(assert_all_called=False) as expo,
        patch("app.services.notification.expo_push.device_token_repository", phones),
        patch("app.services.notification.expo_push.log.error") as errors,
        patch(
            "app.workers.tasks.push_tasks.RedisPoolManager.get_pool", AsyncMock(return_value=pool)
        ),
    ):
        yield World(expo, phones, pool.enqueue_job, errors)


def _tickets(*tickets: dict[str, object]) -> httpx.Response:
    return httpx.Response(200, json={"data": list(tickets)})


async def test_every_phone_is_sent_the_message_and_its_receipts_are_checked_later(
    world: World,
) -> None:
    route = world.expo.post(SEND_URL).mock(
        return_value=_tickets({**OK, "id": "t1"}, {**OK, "id": "t2"})
    )

    assert await send_push({"job_try": 1}, MESSAGE) == "accepted:2"

    world.phones.list_active_tokens.assert_awaited_once_with("u1")
    request = route.calls.last.request
    # A resend after a lost answer replaces the first on the phone: both carry the notification's id.
    assert json.loads(request.content) == [
        {
            "to": token,
            "title": "Send this email?",
            "body": "To Priya Shah: Q3 deck",
            "categoryId": "hil_approval",
            "collapseId": "n1",
            "tag": "n1",
            "data": {"approval_id": "ap_1"},
        }
        for token in (PHONE, TABLET)
    ]
    assert request.extensions["timeout"] == dict.fromkeys(
        ("connect", "read", "write", "pool"), 10.0
    )
    world.enqueue.assert_awaited_once()
    assert world.enqueue.await_args is not None
    assert world.enqueue.await_args.args == ("check_push_receipts", {"t1": PHONE, "t2": TABLET})
    assert world.enqueue.await_args.kwargs["_defer_by"] == timedelta(minutes=15)
    world.phones.deactivate.assert_not_awaited()
    world.errors.assert_not_called()


async def test_a_user_who_signed_out_before_the_send_gets_nothing(world: World) -> None:
    world.phones.list_active_tokens.return_value = []
    route = world.expo.post(SEND_URL)

    assert await send_push({"job_try": 1}, MESSAGE) == "accepted:0"

    assert not route.called
    world.enqueue.assert_not_awaited()


async def test_a_gone_phone_is_retired_and_any_other_refusal_is_reported(world: World) -> None:
    world.phones.list_active_tokens.return_value = [PHONE, TABLET, OLD_PHONE]
    world.expo.post(SEND_URL).mock(return_value=_tickets(TOO_BIG, {**OK, "id": "t2"}, GONE))

    assert await send_push({"job_try": 1}, MESSAGE) == "accepted:1"

    world.phones.deactivate.assert_awaited_once_with([OLD_PHONE])
    world.errors.assert_called_once_with(
        "[NOTIFICATION] Expo refused a push", code="MessageTooBig", reason="over 4096 bytes"
    )
    assert world.enqueue.await_args is not None
    assert world.enqueue.await_args.args[1] == {"t2": TABLET}


@pytest.mark.parametrize("answer", AWAY)
@pytest.mark.parametrize(("job_try", "wait"), [(1, 15), (4, 120)])
async def test_a_send_is_tried_again_later_while_expo_is_away(
    world: World, answer: httpx.Response | httpx.ConnectTimeout, job_try: int, wait: int
) -> None:
    world.expo.post(SEND_URL).mock(side_effect=[answer])

    with pytest.raises(Retry) as retried:
        await send_push({"job_try": job_try}, MESSAGE)

    assert retried.value.defer_score == wait * 1000


async def test_the_last_failed_send_is_given_up_on_loudly(world: World) -> None:
    world.expo.post(SEND_URL).mock(return_value=httpx.Response(503))

    async with captured_wide_event() as live:
        assert await send_push({"job_try": 5}, MESSAGE) == "expo_unavailable"
        event = dict(live)

    assert (event["outcome"], event["reason"]) == ("failed", "expo_unavailable")
    assert (event["notification_id"], event["user"]) == ("n1", {"id": "u1"})
    world.errors.assert_called_once_with(
        "[NOTIFICATION] push given up on", tries=5, error="Expo answered 503"
    )
    world.enqueue.assert_not_awaited()


async def test_a_send_that_never_connected_says_what_stopped_it(world: World) -> None:
    world.expo.post(SEND_URL).mock(side_effect=httpx.ConnectTimeout("slow"))

    await send_push({"job_try": 5}, MESSAGE)

    world.errors.assert_called_once_with(
        "[NOTIFICATION] push given up on", tries=5, error="ConnectTimeout: slow"
    )


async def test_an_answer_that_does_not_cover_every_phone_fails_loudly(world: World) -> None:
    """Tickets pair with phones by position, so a short answer would retire the wrong one."""
    world.expo.post(SEND_URL).mock(return_value=_tickets(GONE))

    with pytest.raises(ValueError, match="zip"):
        await send_push({"job_try": 1}, MESSAGE)

    world.phones.deactivate.assert_not_awaited()


async def test_a_request_expo_calls_malformed_is_not_tried_again(world: World) -> None:
    world.expo.post(SEND_URL).mock(return_value=httpx.Response(400))

    with pytest.raises(httpx.HTTPStatusError):
        await send_push({"job_try": 1}, MESSAGE)


async def test_receipts_retire_the_phones_that_uninstalled_the_app(world: World) -> None:
    route = world.expo.post(RECEIPTS_URL).mock(
        return_value=httpx.Response(200, json={"data": {"t1": OK, "t2": GONE, "t3": UNEXPLAINED}})
    )

    outcome = await check_push_receipts(
        {"job_try": 1}, {"t1": PHONE, "t2": TABLET, "t3": OLD_PHONE}
    )

    assert outcome == "read:3"
    assert json.loads(route.calls.last.request.content) == {"ids": ["t1", "t2", "t3"]}
    world.phones.deactivate.assert_awaited_once_with([TABLET])
    world.errors.assert_called_once_with(
        "[NOTIFICATION] Expo refused a push", code=None, reason="no details"
    )


async def test_a_receipt_that_is_not_ready_is_asked_for_again_before_any_is_acted_on(
    world: World,
) -> None:
    world.expo.post(RECEIPTS_URL).mock(
        return_value=httpx.Response(200, json={"data": {"t2": GONE}})
    )
    tickets = {"t1": PHONE, "t2": TABLET}

    with pytest.raises(Retry) as retried:
        await check_push_receipts({"job_try": 3}, tickets)
    assert retried.value.defer_score == 15 * 60 * 1000
    world.phones.deactivate.assert_not_awaited()

    with patch("app.workers.tasks.push_tasks.log.warning") as warned:
        assert await check_push_receipts({"job_try": 4}, tickets) == "read:1"
    world.phones.deactivate.assert_awaited_once_with([TABLET])
    warned.assert_called_once_with("[NOTIFICATION] push receipts missing", missing=1)


async def test_receipts_are_asked_for_again_while_expo_is_away_then_given_up_on(
    world: World,
) -> None:
    world.expo.post(RECEIPTS_URL).mock(return_value=httpx.Response(503))

    with pytest.raises(Retry) as retried:
        await check_push_receipts({"job_try": 3}, {"t1": PHONE})
    assert retried.value.defer_score == 15 * 60 * 1000

    async with captured_wide_event() as live:
        assert await check_push_receipts({"job_try": 4}, {"t1": PHONE}) == "expo_unavailable"
        event = dict(live)
    assert (event["outcome"], event["reason"]) == ("failed", "expo_unavailable")
