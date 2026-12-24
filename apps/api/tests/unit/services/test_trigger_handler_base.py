"""Tests for TriggerHandler.unregister in app.services.triggers.base."""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from composio_client import APIStatusError, InternalServerError, PermissionDeniedError
import httpx
import pytest

from app.constants.tasks import HEAR_APP_EVENT
from app.services.triggers.base import TriggerEventResult, TriggerHandler, _log_event_timing
from tests.helpers import captured_wide_event


class _StubHandler(TriggerHandler):
    """Minimal concrete handler — only the inherited unregister is under test."""

    @property
    def trigger_names(self) -> list[str]:
        return ["stub_trigger"]

    @property
    def event_types(self) -> set[str]:
        return {"STUB_EVENT"}

    async def register(
        self, user_id: str, owner_id: str, trigger_name: str, trigger_config: Any
    ) -> list[str]:
        return []


def _api_status_error(
    status_code: int, body: str, error_cls: type[APIStatusError] = APIStatusError
) -> APIStatusError:
    """Build the exception the Composio client raises for a non-2xx delete.

    error_cls mirrors the SDK's own status→class mapping: 410 has no dedicated
    subclass and arrives as a bare APIStatusError. The message mirrors the SDK's
    format (Error code: N - <body>) — what reaches Sentry, and all a
    substring-based check would ever see.
    """
    response = httpx.Response(
        status_code, request=httpx.Request("DELETE", "https://backend.composio.dev/api/v3.1/x")
    )
    return error_cls(f"Error code: {status_code} - {body}", response=response, body=None)


_GONE_BODY = '{"error":{"message":"Trigger instance not found","error_code":"TriggerInstance_TriggerInstanceGone"}}'


@pytest.fixture
def composio_delete() -> Iterator[MagicMock]:
    """Patch get_composio_service and yield the mocked triggers.delete."""
    with patch("app.services.triggers.base.get_composio_service") as get_service:
        delete = MagicMock()
        get_service.return_value.composio.triggers.delete = delete
        yield delete


@pytest.mark.unit
class TestUnregister:
    async def test_no_trigger_ids_short_circuits(self, composio_delete: MagicMock) -> None:
        assert await _StubHandler().unregister("user-1", []) is True
        composio_delete.assert_not_called()

    async def test_successful_deletion_reports_success(self, composio_delete: MagicMock) -> None:
        assert await _StubHandler().unregister("user-1", ["ti_a", "ti_b"]) is True
        assert composio_delete.call_count == 2

    @pytest.mark.regression
    async def test_410_gone_is_treated_as_already_unregistered(
        self, composio_delete: MagicMock
    ) -> None:
        composio_delete.side_effect = _api_status_error(410, _GONE_BODY)

        assert await _StubHandler().unregister("user-1", ["ti_gone"]) is True

    @pytest.mark.regression
    async def test_410_gone_does_not_stop_remaining_deletions(
        self, composio_delete: MagicMock
    ) -> None:
        composio_delete.side_effect = [_api_status_error(410, _GONE_BODY), None]

        assert await _StubHandler().unregister("user-1", ["ti_gone", "ti_live"]) is True
        assert composio_delete.call_count == 2

    async def test_non_410_error_whose_body_mentions_410_is_a_failure(
        self, composio_delete: MagicMock
    ) -> None:
        """A substring check on "410" is wrong: Composio echoes the trigger id in the error body, and an id containing 410 isn't a delete."""
        composio_delete.side_effect = _api_status_error(
            500, '{"error":{"message":"upstream failed for ti_410abc"}}', InternalServerError
        )

        assert await _StubHandler().unregister("user-1", ["ti_410abc"]) is False

    async def test_other_api_status_error_reports_failure(self, composio_delete: MagicMock) -> None:
        composio_delete.side_effect = _api_status_error(
            403, '{"error":{"message":"Forbidden"}}', PermissionDeniedError
        )

        assert await _StubHandler().unregister("user-1", ["ti_a"]) is False

    async def test_non_http_exception_reports_failure(self, composio_delete: MagicMock) -> None:
        composio_delete.side_effect = ConnectionError("boom")

        assert await _StubHandler().unregister("user-1", ["ti_a"]) is False


@pytest.mark.unit
class TestAnEventIsOfferedToTasks:
    async def test_each_trigger_it_may_fire_is_a_job_of_its_own_with_one_shared_key(self) -> None:
        enqueue = AsyncMock()
        with (
            patch.object(_StubHandler, "trigger_names", ["one", "two"]),
            patch("app.services.triggers.base.RedisPoolManager.get_pool", AsyncMock()),
            patch("app.services.triggers.base.enqueue_worker_job", enqueue),
        ):
            result = await _StubHandler().process_event(
                "STUB_EVENT", "tid-1", "user-1", {"message_id": "m1"}
            )

        assert result == TriggerEventResult(status="success", message="Offered to 2 listeners")

        events = [call.args[2] for call in enqueue.await_args_list]
        assert {call.args[1] for call in enqueue.await_args_list} == {HEAR_APP_EVENT}
        assert [event.trigger_name for event in events] == ["one", "two"]
        assert {event.key for event in events} == {"m1"}
        assert {(e.user_id, e.provider_trigger_id, e.is_timed) for e in events} == {
            ("user-1", "tid-1", False)
        }

    async def test_an_event_that_cannot_be_queued_fails_loud(self) -> None:
        with (
            patch(
                "app.services.triggers.base.RedisPoolManager.get_pool",
                AsyncMock(side_effect=ConnectionError("redis down")),
            ),
            pytest.raises(ConnectionError),
        ):
            await _StubHandler().process_event("STUB_EVENT", "tid-1", "user-1", {"id": "e1"})


@pytest.mark.unit
class TestEventTimingInstrumentation:
    """The webhook-lag fields a calendar payload puts on the wide event."""

    _NOW = datetime(2026, 1, 1, 9, 50, 30, tzinfo=UTC)
    _START = "2026-01-01T10:00:00+00:00"

    async def test_a_countdown_event_records_its_start_and_webhook_lag(self) -> None:
        payload = {"start_time": self._START, "countdown_window_minutes": 10}

        async with captured_wide_event() as event:
            _log_event_timing(payload, self._NOW)

        assert event["event_start_time_utc"] == self._START
        assert event["event_start_time_raw"] == self._START
        assert event["seconds_until_event"] == 570
        assert event["countdown_window_minutes"] == 10
        assert event["webhook_lag_seconds"] == 30

    async def test_a_camel_case_naive_start_is_read_as_utc_without_a_lag(self) -> None:
        async with captured_wide_event() as event:
            _log_event_timing({"startTime": "2026-01-01T10:00:00"}, self._NOW)

        assert event["event_start_time_utc"] == self._START
        assert event["event_start_time_raw"] == "2026-01-01T10:00:00"
        assert "webhook_lag_seconds" not in event

    async def test_a_non_integer_countdown_records_nothing(self) -> None:
        payload = {"start_time": self._START, "countdown_window_minutes": "10"}

        async with captured_wide_event() as event:
            _log_event_timing(payload, self._NOW)

        assert "event_start_time_utc" not in event
        assert "webhook_lag_seconds" not in event
