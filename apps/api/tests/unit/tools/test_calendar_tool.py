"""Unit tests for app.agents.tools.integrations.calendar_tool.

The pure helpers are exercised with no mocking at all; the Composio-registered
tool bodies are exercised for real with only the true I/O boundaries faked
(proxy_request_sync, the async calendar_service / user_repository reads,
the LangGraph stream writer and config).

Five production bugs were found while writing these tests and fixed at the root
in calendar_tool.py / calendar_models.py; the tests that pin them down are
marked with a "BUG:" comment.
"""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, tzinfo
import re
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

from langchain_core.runnables.config import var_child_runnable_config
from pydantic import ValidationError
import pytest

from app.agents.tools.execute.dispatch import dispatch_config_for
from app.agents.tools.integrations.calendar_tool import (
    _calendar_card,
    _extract_datetime,
    _next_attended,
    _run_config_home_timezone,
    _run_sync,
    register_calendar_custom_tools,
)
from app.constants.calendar import DEFAULT_CALENDAR_COLOR
from app.models import calendar_models
from app.models.agent_config import ComposioAccountSelection
from app.models.calendar_models import (
    AddRecurrenceInput,
    CalendarEventsResponse,
    CalendarListResponse,
    CalendarSearchResult,
    CalendarSummary,
    CreateEventInput,
    DeleteEventInput,
    EventReference,
    FetchEventsInput,
    FindEventInput,
    GetDaySummaryInput,
    GetEventInput,
    GoogleCalendarEventDateTime,
    GoogleCalendarEventResource,
    ListCalendarsInput,
    PatchEventInput,
    SingleEventInput,
)
from app.models.common_models import GatherContextInput
from app.models.integrations.composio import CustomToolAuthCredentials
from app.models.user_models import UserDocument
from app.services.calendar_service import format_event_for_frontend
from app.services.composio.account_scope import account_scope, current_selection
from app.services.composio.proxy_client import ProxyRequest
from app.utils.calendar_utils import CALENDAR_API_BASE
from app.utils.concurrency import reset_captured_loop, run_on_captured_loop
from app.utils.errors import AppError
from tests.helpers import last_await

MODULE = "app.agents.tools.integrations.calendar_tool"
AUTH: dict[str, Any] = {"user_id": "user-42"}
EXECUTE_REQUEST = MagicMock()
# How a rejected draft reads inside "All events failed validation: [...]".
_NO_ZONE_FAILURE = (
    "'error': 'start_datetime has no UTC offset and no home timezone is configured: "
    "pass an explicit offset (e.g. 2026-09-21T11:00:00+05:30).'"
)
_EMPTY_RANGE_FAILURE = "'error': 'end_datetime must be after start_datetime.'"


def _tools() -> dict[str, Any]:
    """Register the calendar custom tools against a fake Composio and capture them."""
    captured: dict[str, Any] = {}
    composio = MagicMock()

    def custom_tool(**_kwargs: Any) -> Any:
        def decorator(fn: Any) -> Any:
            captured[fn.__name__] = fn
            return fn

        return decorator

    composio.tools.custom_tool = custom_tool
    register_calendar_custom_tools(composio)
    return captured


_IST_CONFIG = {"configurable": {"user_timezone": "+05:30"}}


@pytest.fixture
def tools() -> dict[str, Any]:
    return _tools()


def _display_rows(events: list[GoogleCalendarEventResource]) -> list[dict[str, object]]:
    """Return the rows a card shows when calendar names and colours could not be loaded."""
    return [format_event_for_frontend(event, {}, {}).model_dump() for event in events]


def _assert_metadata_failure_logged(logged: MagicMock, error_type: str, error: str) -> None:
    """Assert a calendar-list failure was reported once, naming whose card and why, not swallowed."""
    warnings = [
        c for c in logged.warning.call_args_list if "Calendar metadata unavailable" in c.args[0]
    ]
    assert len(warnings) == 1
    assert warnings[0].kwargs == {
        "user_id": AUTH["user_id"],
        "error_type": error_type,
        "error": error,
    }


@pytest.fixture(autouse=True)
def _no_captured_server_loop() -> Iterator[None]:
    """Run the tool bodies in a loop-less sync context, like the e2e graph harness.

    With no captured server loop, _run_sync runs the (mocked, loop-agnostic)
    services on a fresh loop. Clearing the global guards against a captured loop
    leaking in from another test, which would make _run_sync dispatch onto a
    closed loop.
    """
    reset_captured_loop()
    yield
    reset_captured_loop()


@pytest.fixture(autouse=True)
def _quiet_client_announce() -> Iterator[None]:
    """Stand in for the socket announce a write makes: on _run_sync's fresh loop a real Redis client, bound to another, fails."""
    with patch(f"{MODULE}.calendar_service.announce_calendar_changed", new_callable=AsyncMock):
        yield


@pytest.fixture
def writer():
    """Capture everything the tool pushes to the LangGraph stream."""
    sink = MagicMock()
    with patch(f"{MODULE}.current_stream_writer", return_value=sink):
        yield sink


def _event(payload: dict[str, Any]) -> GoogleCalendarEventResource:
    return GoogleCalendarEventResource.model_validate(payload)


def _timed_event(
    start: str, end: str, summary: str = "Event", calendar_id: str = "primary"
) -> GoogleCalendarEventResource:
    return _event(
        {
            "summary": summary,
            "start": {"dateTime": start},
            "end": {"dateTime": end},
            "calendarId": calendar_id,
        }
    )


#: One event as Google sends it: a day of a series, organized by someone else, with everything set.
_GOOGLE_EVENT: dict[str, Any] = {
    "id": "design",
    "calendarId": "primary",
    "summary": "Design review",
    "start": {"dateTime": "2026-03-14T21:00:00+00:00"},
    "end": {"dateTime": "2026-03-14T22:00:00+00:00"},
    "location": "Room 4B",
    "description": "Agenda:\n  checkout, icons",
    "hangoutLink": "https://meet.google.com/abc",
    "recurringEventId": "design-series",
    "organizer": {"email": "priya@northwind.io", "displayName": "Priya Shah"},
    "attendees": [
        {
            "email": "priya@northwind.io",
            "displayName": "Priya Shah",
            "responseStatus": "accepted",
        },
        {"email": "me@acme-corp.com", "self": True, "responseStatus": "accepted"},
        {"email": "marcus@acme-corp.com", "responseStatus": "needsAction"},
        {"email": "room-4b@resource.calendar.google.com", "resource": True},
    ],
}


def _events_response(
    events: list[GoogleCalendarEventResource], *, has_more: bool = False
) -> CalendarEventsResponse:
    return CalendarEventsResponse(
        events=events, selected_calendars=[], has_more=has_more, calendars_truncated=[]
    )


# ---------------------------------------------------------------------------
# _extract_datetime
# ---------------------------------------------------------------------------


def _when(**payload: object) -> GoogleCalendarEventDateTime:
    return GoogleCalendarEventDateTime.model_validate(payload)


class TestExtractDatetime:
    def test_empty_bounds_yield_empty_string(self) -> None:
        assert _extract_datetime(_when()) == ""

    def test_datetime_key_wins_over_date(self) -> None:
        assert (
            _extract_datetime(_when(dateTime="2026-01-15T10:00:00Z", date="2026-01-15"))
            == "2026-01-15T10:00:00Z"
        )

    def test_falls_back_to_date_for_all_day(self) -> None:
        assert _extract_datetime(_when(date="2026-01-15")) == "2026-01-15"

    def test_blank_datetime_falls_back_to_date(self) -> None:
        assert _extract_datetime(_when(dateTime="", date="2026-01-15")) == "2026-01-15"

    def test_bounds_without_time_keys_yield_empty_string(self) -> None:
        assert _extract_datetime(_when(timeZone="UTC")) == ""

    def test_non_string_value_is_rejected_at_the_boundary(self) -> None:
        # Google never returns this, but a malformed payload must not leak an int
        # into a schema the frontend types as a string — it fails validation
        # where the payload is parsed instead of reaching the stream.
        with pytest.raises(ValidationError):
            _when(dateTime=1737000000)


# ---------------------------------------------------------------------------
# _calendar_card
# ---------------------------------------------------------------------------


class TestCalendarCard:
    def test_google_shape(self) -> None:
        assert _calendar_card(
            CalendarSummary(
                summary="Work",
                id="work@group.calendar.google.com",
                description="team",
                backgroundColor="#ff0000",
            )
        ).model_dump() == {
            "name": "Work",
            "id": "work@group.calendar.google.com",
            "description": "team",
            "backgroundColor": "#ff0000",
        }

    def test_missing_fields_do_not_raise(self) -> None:
        out = _calendar_card(CalendarSummary())
        assert out.name is None
        assert out.id is None
        assert out.backgroundColor is None


# ---------------------------------------------------------------------------
# auth credentials
# ---------------------------------------------------------------------------


class TestAuthCredentials:
    def test_returns_user_id(self) -> None:
        assert CustomToolAuthCredentials.parse({"user_id": "abc"}).user_id == "abc"

    @pytest.mark.parametrize(
        "creds",
        [{}, {"user_id": ""}, {"user_id": None}, {"user_id": 123}, {"userId": "abc"}],
        ids=["missing", "blank", "none", "int", "wrong-key"],
    )
    def test_rejects_unusable_credentials(self, creds: dict[str, Any]) -> None:
        with pytest.raises(ValueError, match="Missing user_id"):
            CustomToolAuthCredentials.parse(creds)

    @pytest.mark.parametrize(
        "creds",
        [{}, {"user_id": ""}, {"user_id": None}, {"user_id": 123}, {"userId": "abc"}],
        ids=["missing", "blank", "none", "int", "wrong-key"],
    )
    def test_tool_bodies_reject_unusable_credentials(self, tools, creds: dict[str, Any]) -> None:
        with patch(f"{MODULE}.proxy_request_sync") as proxy:
            with pytest.raises(ValueError, match="Missing user_id"):
                tools["CUSTOM_GET_EVENT"](
                    GetEventInput(events=[EventReference(event_id="e1")]), EXECUTE_REQUEST, creds
                )
        proxy.assert_not_called()


# ---------------------------------------------------------------------------
# _run_config_home_timezone
# ---------------------------------------------------------------------------


class TestGetUserTimezone:
    def test_returns_tzinfo_from_config(self) -> None:
        cfg = {"configurable": {"user_timezone": "+05:30"}}
        with patch(f"{MODULE}.get_config", return_value=cfg):
            tz = _run_config_home_timezone()
        assert tz is not None
        assert tz.utcoffset(None) == timedelta(hours=5, minutes=30)

    def test_returns_none_when_config_has_no_timezone(self) -> None:
        with patch(f"{MODULE}.get_config", return_value={"configurable": {}}):
            assert _run_config_home_timezone() is None

    def test_returns_none_when_configurable_is_none(self) -> None:
        with patch(f"{MODULE}.get_config", return_value={"configurable": None}):
            assert _run_config_home_timezone() is None

    def test_returns_none_outside_runnable_context(self) -> None:
        with patch(f"{MODULE}.get_config", side_effect=RuntimeError("no context")):
            assert _run_config_home_timezone() is None


# ---------------------------------------------------------------------------
# registration
# ---------------------------------------------------------------------------


class TestRegistration:
    def test_every_registered_function_is_returned_as_a_tool_name(self) -> None:
        composio = MagicMock()
        captured: dict[str, Any] = {}

        def custom_tool(**kwargs: Any) -> Any:
            assert kwargs == {"toolkit": "GOOGLECALENDAR"}

            def decorator(fn: Any) -> Any:
                captured[fn.__name__] = fn
                return fn

            return decorator

        composio.tools.custom_tool = custom_tool
        names = register_calendar_custom_tools(composio)

        assert sorted(names) == sorted(f"GOOGLECALENDAR_{fn}" for fn in captured)

    def test_docstrings_are_attached_for_llm_tool_selection(self, tools: dict[str, Any]) -> None:
        for name, fn in tools.items():
            assert fn.__doc__, f"{name} has no docstring"


# ---------------------------------------------------------------------------
# CUSTOM_LIST_CALENDARS
# ---------------------------------------------------------------------------


_CALENDAR_LIST = CalendarListResponse.model_validate(
    {
        "kind": "calendar#calendarList",
        "items": [
            {"id": "primary", "summary": "Work", "backgroundColor": "#abc", "etag": "e1"},
        ],
    }
)


class TestListCalendars:
    def test_short_returns_the_trimmed_projection_and_streams_it(self, tools, writer) -> None:
        with patch(
            "app.services.calendar_service.list_calendars",
            new=AsyncMock(return_value=_CALENDAR_LIST),
        ) as mock_list:
            out = tools["CUSTOM_LIST_CALENDARS"](ListCalendarsInput(), EXECUTE_REQUEST, AUTH)

        assert out == {
            "calendars": [
                {
                    "id": "primary",
                    "summary": "Work",
                    "description": None,
                    "backgroundColor": "#abc",
                }
            ]
        }
        assert last_await(mock_list).args == ("user-42",)
        assert writer.call_args[0][0] == {
            "calendar_list_fetch_data": [
                {
                    "name": "Work",
                    "id": "primary",
                    "description": None,
                    "backgroundColor": "#abc",
                }
            ]
        }

    def test_short_false_returns_googles_full_entries_verbatim(self, tools, writer) -> None:
        with patch(
            "app.services.calendar_service.list_calendars",
            new=AsyncMock(return_value=_CALENDAR_LIST),
        ):
            out = tools["CUSTOM_LIST_CALENDARS"](
                ListCalendarsInput(short=False), EXECUTE_REQUEST, AUTH
            )
        # Every key Google sent survives, including the ones the short view drops.
        assert out["calendars"] == [
            {"id": "primary", "summary": "Work", "backgroundColor": "#abc", "etag": "e1"}
        ]

    def test_nothing_is_streamed_when_there_are_no_calendars(self, tools, writer) -> None:
        with patch(
            "app.services.calendar_service.list_calendars",
            new=AsyncMock(return_value=CalendarListResponse()),
        ):
            out = tools["CUSTOM_LIST_CALENDARS"](ListCalendarsInput(), EXECUTE_REQUEST, AUTH)
        assert out == {"calendars": []}
        writer.assert_not_called()

    def test_missing_user_id_fails_before_any_service_call(self, tools) -> None:
        with patch("app.services.calendar_service.list_calendars", new=AsyncMock()) as mock_list:
            with pytest.raises(ValueError, match="Missing user_id"):
                tools["CUSTOM_LIST_CALENDARS"](ListCalendarsInput(), EXECUTE_REQUEST, {})
        mock_list.assert_not_awaited()


# ---------------------------------------------------------------------------
# CUSTOM_GET_DAY_SUMMARY
# ---------------------------------------------------------------------------


class _FrozenDatetime(datetime):
    """datetime with a pinned now() — everything else is the real thing."""

    _instant = datetime(2026, 3, 14, 20, 30, tzinfo=UTC)

    @classmethod
    def now(cls, tz: tzinfo | None = None) -> "_FrozenDatetime":
        # Rebuilt through cls so the pinned instant comes back as this subclass:
        # datetime.now() is declared to return Self, and handing back a plain
        # datetime would break that contract for every caller under patch.
        inst = cls._instant.astimezone(tz) if tz is not None else cls._instant.replace(tzinfo=None)
        return cls.fromisoformat(inst.isoformat())


class TestRunSync:
    async def _coro(self) -> str:
        return "unused"

    def test_forwards_the_timeout_to_the_captured_loop_dispatch(self) -> None:
        # With no running loop on this thread, _run_sync dispatches onto the
        # captured server loop and must forward the caller's timeout unchanged —
        # that is the timeout=5 guard CUSTOM_GET_DAY_SUMMARY relies on.
        sentinel = object()
        coro = self._coro()
        with patch(f"{MODULE}.run_on_captured_loop", return_value=sentinel) as dispatch:
            assert _run_sync(coro, timeout=3.0) is sentinel
        assert dispatch.call_args.args[0] is coro
        assert dispatch.call_args.kwargs == {"timeout": 3.0}
        coro.close()

    async def test_inside_a_running_loop_the_coroutine_sees_the_account_scope(self) -> None:
        # The nested-loop branch runs the coroutine on a fresh thread; the scope must follow.
        work = ComposioAccountSelection(toolkit="googlecalendar", connected_account_id="ca_work")

        async def scoped() -> str | None:
            selection = current_selection("googlecalendar")
            return selection.connected_account_id if selection else None

        with account_scope(work):
            assert _run_sync(scoped(), timeout=5.0) == "ca_work"


class TestGetDaySummary:
    def _run(self, tools, request, *, events, user=None, metadata=None, raises_metadata=False):
        metadata_mock = (
            AsyncMock(side_effect=RuntimeError("calendar list down"))
            if raises_metadata
            # Only the caller's calendars are named; anyone else's lookup fails.
            else AsyncMock(
                side_effect=lambda user_id: {AUTH["user_id"]: metadata or ({}, {})}[user_id]
            )
        )
        user_doc = (
            UserDocument.model_validate({"email": "user@example.com", **user})
            if user is not None
            else None
        )
        with (
            patch(f"{MODULE}.user_repository.get", new=AsyncMock(return_value=user_doc)),
            patch(
                "app.services.calendar_service.get_calendar_events",
                new=AsyncMock(return_value=_events_response(events)),
            ) as mock_events,
            patch("app.services.calendar_service.get_calendar_metadata_map", new=metadata_mock),
        ):
            out = tools["CUSTOM_GET_DAY_SUMMARY"](request, EXECUTE_REQUEST, AUTH)
        return out, mock_events

    def test_window_is_the_whole_day_in_the_users_timezone(self, tools, writer) -> None:
        out, mock_events = self._run(
            tools,
            GetDaySummaryInput(date="2026-03-15"),
            events=[],
            user={"timezone": "Asia/Kolkata"},
        )
        kwargs = last_await(mock_events).kwargs
        assert kwargs["time_min"] == "2026-03-15T00:00:00+05:30"
        assert kwargs["time_max"] == "2026-03-16T00:00:00+05:30"
        assert kwargs["max_results"] == 100
        assert kwargs["selected_calendars"] is None
        assert out["date"] == "2026-03-15"
        assert out["timezone"] == "Asia/Kolkata"

    def test_user_lookup_is_for_the_caller_and_bounded_to_five_seconds(self, tools, writer) -> None:
        user_lookup = AsyncMock(
            return_value=UserDocument.model_validate(
                {"email": "user@example.com", "timezone": "UTC"}
            )
        )
        with (
            patch(f"{MODULE}.user_repository.get", new=user_lookup),
            patch(
                "app.services.calendar_service.get_calendar_events",
                new=AsyncMock(return_value=_events_response([])),
            ),
            patch(
                "app.services.calendar_service.get_calendar_metadata_map",
                new=AsyncMock(return_value=({}, {})),
            ),
            patch(f"{MODULE}.run_on_captured_loop", wraps=run_on_captured_loop) as dispatch,
        ):
            tools["CUSTOM_GET_DAY_SUMMARY"](
                GetDaySummaryInput(date="2026-03-15"), EXECUTE_REQUEST, AUTH
            )
        user_lookup.assert_awaited_once_with("user-42")
        assert 5 in [c.kwargs.get("timeout") for c in dispatch.call_args_list]

    def test_fixed_offset_timezone_is_supported(self, tools, writer) -> None:
        # A stored "+05:30" home zone makes zoneinfo.ZoneInfo raise; Timezone.parse
        # must absorb it rather than blowing up the whole tool.
        out, mock_events = self._run(
            tools,
            GetDaySummaryInput(date="2026-03-15"),
            events=[],
            user={"timezone": "+05:30"},
        )
        assert out["timezone"] == "+05:30"
        assert last_await(mock_events).kwargs["time_min"] == "2026-03-15T00:00:00+05:30"

    def test_missing_user_falls_back_to_utc(self, tools, writer) -> None:
        out, mock_events = self._run(
            tools, GetDaySummaryInput(date="2026-03-15"), events=[], user=None
        )
        assert out["timezone"] == "UTC"
        assert last_await(mock_events).kwargs["time_min"] == "2026-03-15T00:00:00+00:00"

    def test_user_lookup_failure_falls_back_to_utc(self, tools, writer) -> None:
        with (
            patch(
                f"{MODULE}.user_repository.get",
                new=AsyncMock(side_effect=RuntimeError("database down")),
            ),
            patch(
                "app.services.calendar_service.get_calendar_events",
                new=AsyncMock(return_value=_events_response([])),
            ),
            patch(
                "app.services.calendar_service.get_calendar_metadata_map",
                new=AsyncMock(return_value=({}, {})),
            ),
        ):
            out = tools["CUSTOM_GET_DAY_SUMMARY"](
                GetDaySummaryInput(date="2026-03-15"), EXECUTE_REQUEST, AUTH
            )
        assert out["timezone"] == "UTC"

    @pytest.mark.parametrize("bad", ["15-03-2026", "2026/03/15", "tomorrow", "2026-13-45"])
    def test_malformed_date_is_rejected(self, tools, bad: str) -> None:
        with pytest.raises(ValueError, match="Invalid date format"):
            self._run(tools, GetDaySummaryInput(date=bad), events=[])

    def test_blank_date_is_treated_as_today(self, tools, writer) -> None:
        with patch(f"{MODULE}.datetime", _FrozenDatetime):
            out, _ = self._run(
                tools, GetDaySummaryInput(date=""), events=[], user={"timezone": "Asia/Kolkata"}
            )
        assert out["date"] == "2026-03-15"

    def test_busy_hours_sums_only_timed_events(self, tools, writer) -> None:
        events = [
            _timed_event("2026-03-15T09:00:00+00:00", "2026-03-15T10:30:00+00:00"),
            _timed_event("2026-03-15T13:00:00Z", "2026-03-15T14:00:00Z"),
            _event(
                {
                    "summary": "Holiday",
                    "start": {"date": "2026-03-15"},
                    "end": {"date": "2026-03-16"},
                }
            ),
            _event(
                {
                    "summary": "Half-typed",
                    "start": {"dateTime": "2026-03-15T15:00:00Z"},
                    "end": {"date": "2026-03-16"},
                }
            ),
        ]
        out, _ = self._run(tools, GetDaySummaryInput(date="2026-03-15"), events=events)
        assert out["busy_hours"] == 2.5

    def test_next_event_is_the_first_future_event_today(self, tools, writer) -> None:
        events = [
            _timed_event("2026-03-14T18:00:00+00:00", "2026-03-14T19:00:00+00:00", "past"),
            _timed_event("2026-03-14T21:00:00+00:00", "2026-03-14T22:00:00+00:00", "next"),
            _timed_event("2026-03-14T23:00:00+00:00", "2026-03-14T23:30:00+00:00", "later"),
        ]
        with patch(f"{MODULE}.datetime", _FrozenDatetime):
            out, _ = self._run(tools, GetDaySummaryInput(date="2026-03-14"), events=events)
        assert out["next_event"]["summary"] == "next"

    def test_next_event_is_none_for_a_day_that_is_not_today(self, tools, writer) -> None:
        events = [_timed_event("2026-03-20T21:00:00+00:00", "2026-03-20T22:00:00+00:00")]
        with patch(f"{MODULE}.datetime", _FrozenDatetime):
            out, _ = self._run(tools, GetDaySummaryInput(date="2026-03-20"), events=events)
        assert out["next_event"] is None

    def test_an_event_starting_exactly_now_is_not_the_next_event(self, tools, writer) -> None:
        events = [
            _timed_event("2026-03-14T20:30:00+00:00", "2026-03-14T21:00:00+00:00", "starting now"),
            _timed_event("2026-03-14T21:00:00+00:00", "2026-03-14T22:00:00+00:00", "next"),
        ]
        with patch(f"{MODULE}.datetime", _FrozenDatetime):
            out, _ = self._run(tools, GetDaySummaryInput(date="2026-03-14"), events=events)
        assert out["next_event"]["summary"] == "next"

    def test_next_event_is_none_when_every_event_has_passed(self, tools, writer) -> None:
        events = [_timed_event("2026-03-14T08:00:00+00:00", "2026-03-14T09:00:00+00:00")]
        with patch(f"{MODULE}.datetime", _FrozenDatetime):
            out, _ = self._run(tools, GetDaySummaryInput(date="2026-03-14"), events=events)
        assert out["next_event"] is None

    def test_events_are_formatted_and_streamed(self, tools, writer) -> None:
        events = [_timed_event("2026-03-15T09:00:00Z", "2026-03-15T10:00:00Z", "Standup", "cal-1")]
        out, _ = self._run(
            tools,
            GetDaySummaryInput(date="2026-03-15"),
            events=events,
            metadata=({"cal-1": "#ff0000"}, {"cal-1": "Team"}),
        )
        shown = {
            "summary": "Standup",
            "start_time": "2026-03-15T09:00:00Z",
            "end_time": "2026-03-15T10:00:00Z",
            "calendar_name": "Team",
        }
        assert out["events"] == [{**shown, "id": "", "calendar_id": "cal-1"}]
        assert writer.call_args[0][0] == {
            "calendar_fetch_data": [{**shown, "background_color": "#ff0000"}]
        }

    @pytest.mark.regression
    def test_what_they_declined_or_left_free_takes_no_time(self, tools, writer) -> None:
        """Regression: a declined meeting counted as busy and could be named as the next one."""
        declined = _event(
            {**_GOOGLE_EVENT, "attendees": [{"self": True, "responseStatus": "declined"}]}
        )
        free = _event({**_GOOGLE_EVENT, "transparency": "transparent"})
        attended = _timed_event(
            "2026-03-14T22:00:00+00:00", "2026-03-14T23:00:00+00:00", "attended"
        )

        with patch(f"{MODULE}.datetime", _FrozenDatetime):
            out, _ = self._run(
                tools, GetDaySummaryInput(date="2026-03-14"), events=[declined, free, attended]
            )

        assert out["busy_hours"] == 1.0
        assert out["next_event"]["summary"] == "attended"

    def test_metadata_failure_falls_back_to_raw_events(self, tools, writer) -> None:
        events = [_timed_event("2026-03-15T09:00:00Z", "2026-03-15T10:00:00Z")]
        with patch(f"{MODULE}.log") as logged:
            out, _ = self._run(
                tools, GetDaySummaryInput(date="2026-03-15"), events=events, raises_metadata=True
            )
        assert [event["calendar_id"] for event in out["events"]] == ["primary"]
        assert writer.call_args[0][0] == {"calendar_fetch_data": _display_rows(events)}
        _assert_metadata_failure_logged(logged, "RuntimeError", "calendar list down")

    def test_a_failed_user_lookup_falls_back_to_utc_and_says_so(self, tools, writer) -> None:
        with (
            patch(f"{MODULE}.log") as logged,
            patch(f"{MODULE}.user_repository.get", new=AsyncMock(side_effect=RuntimeError("down"))),
            patch(
                "app.services.calendar_service.get_calendar_events",
                new=AsyncMock(return_value=_events_response([])),
            ) as mock_events,
            patch(
                "app.services.calendar_service.get_calendar_metadata_map",
                new=AsyncMock(return_value=({}, {})),
            ),
        ):
            tools["CUSTOM_GET_DAY_SUMMARY"](
                GetDaySummaryInput(date="2026-03-15"), EXECUTE_REQUEST, AUTH
            )
        assert last_await(mock_events).kwargs["time_min"] == "2026-03-15T00:00:00+00:00"
        warnings = [c for c in logged.warning.call_args_list if "day summary" in c.args[0]]
        assert len(warnings) == 1
        assert warnings[0].kwargs == {"user_id": AUTH["user_id"], "error_type": "RuntimeError"}

    def test_nothing_is_streamed_for_an_empty_day(self, tools, writer) -> None:
        self._run(tools, GetDaySummaryInput(date="2026-03-15"), events=[])
        writer.assert_not_called()

    def test_today_is_resolved_in_the_users_timezone(self, tools, writer) -> None:
        # BUG: GetDaySummaryInput.date defaulted to the server's local date via default_factory,
        # so a user in Asia/Kolkata asking "what's on today?" between 00:00-05:30 local got
        # yesterday's schedule from a UTC server; the date must be resolved from the user's own zone.
        with patch(f"{MODULE}.datetime", _FrozenDatetime):
            out, mock_events = self._run(
                tools, GetDaySummaryInput(), events=[], user={"timezone": "Asia/Kolkata"}
            )
        assert out["date"] == "2026-03-15"
        assert last_await(mock_events).kwargs["time_min"] == "2026-03-15T00:00:00+05:30"


# ---------------------------------------------------------------------------
# CUSTOM_FETCH_EVENTS
# ---------------------------------------------------------------------------


class TestFetchEvents:
    def _run(self, tools, request, *, events, has_more=False, metadata=None, raises_metadata=False):
        metadata_mock = (
            AsyncMock(side_effect=RuntimeError("down"))
            if raises_metadata
            else AsyncMock(return_value=metadata or ({}, {}))
        )
        with (
            patch(
                "app.services.calendar_service.get_calendar_events",
                new=AsyncMock(return_value=_events_response(events, has_more=has_more)),
            ) as mock_events,
            patch("app.services.calendar_service.get_calendar_metadata_map", new=metadata_mock),
        ):
            out = tools["CUSTOM_FETCH_EVENTS"](request, EXECUTE_REQUEST, AUTH)
        return out, mock_events

    def test_time_min_defaults_to_now_in_utc(self, tools, writer) -> None:
        with patch(f"{MODULE}.datetime", _FrozenDatetime):
            _, mock_events = self._run(tools, FetchEventsInput(), events=[])
        assert last_await(mock_events).kwargs["time_min"] == "2026-03-14T20:30:00+00:00"

    def test_explicit_filters_are_forwarded(self, tools, writer) -> None:
        _, mock_events = self._run(
            tools,
            FetchEventsInput(
                calendar_ids=["a", "b"],
                time_min="2026-01-01T00:00:00Z",
                time_max="2026-01-02T00:00:00Z",
                max_results=7,
            ),
            events=[],
        )
        assert last_await(mock_events).kwargs == {
            "user_id": "user-42",
            "selected_calendars": ["a", "b"],
            "time_min": "2026-01-01T00:00:00Z",
            "time_max": "2026-01-02T00:00:00Z",
            "max_results": 7,
        }

    @pytest.mark.regression
    def test_bounds_without_an_offset_are_read_in_the_users_zone(self, tools, writer) -> None:
        request = FetchEventsInput(time_min="2026-01-15T00:00:00", time_max="2026-01-16T00:00:00")
        with patch(f"{MODULE}.get_config", return_value=_IST_CONFIG):
            _, mock_events = self._run(tools, request, events=[])
        assert last_await(mock_events).kwargs["time_min"] == "2026-01-15T00:00:00+05:30"
        assert last_await(mock_events).kwargs["time_max"] == "2026-01-16T00:00:00+05:30"

    @pytest.mark.regression
    @pytest.mark.parametrize("field", ["time_min", "time_max"])
    def test_a_bound_that_is_no_time_is_refused_by_name(self, tools, writer, field: str) -> None:
        with pytest.raises(ValueError, match=f"^Invalid {field} format: "):
            self._run(tools, FetchEventsInput.model_validate({field: "soon"}), events=[])

    def test_empty_calendar_ids_means_all_selected_calendars(self, tools, writer) -> None:
        _, mock_events = self._run(tools, FetchEventsInput(calendar_ids=[]), events=[])
        assert last_await(mock_events).kwargs["selected_calendars"] is None

    def test_none_calendar_ids_means_all_selected_calendars(self, tools, writer) -> None:
        # The tool docstring tells the model to pass calendar_ids=None for "all
        # calendars", but the field was typed list[str] and rejected None with a
        # Pydantic list_type error, breaking every no-ids fetch. It must accept None.
        _, mock_events = self._run(tools, FetchEventsInput(calendar_ids=None), events=[])
        assert last_await(mock_events).kwargs["selected_calendars"] is None

    def test_events_are_formatted_and_has_more_is_propagated(self, tools, writer) -> None:
        events = [_timed_event("2026-01-01T09:00:00Z", "2026-01-01T10:00:00Z", "Sync", "cal-1")]
        out, _ = self._run(
            tools,
            FetchEventsInput(),
            events=events,
            has_more=True,
            metadata=({"cal-1": "#0f0"}, {"cal-1": "Team"}),
        )
        assert out["has_more"] is True
        assert out["events"][0]["calendar_name"] == "Team"
        [shown] = writer.call_args[0][0]["calendar_fetch_data"]
        assert shown["calendar_name"] == "Team"
        assert shown["background_color"] == "#0f0"

    @pytest.mark.regression
    def test_a_read_carries_what_it_takes_to_answer_about_an_event_and_change_it(
        self, tools, writer
    ) -> None:
        """Regression: a list without ids, guests or places sent the agent to read the calendar again."""
        out, _ = self._run(tools, FetchEventsInput(), events=[_event(_GOOGLE_EVENT)])

        assert out["events"] == [
            {
                "id": "design",
                "calendar_id": "primary",
                "calendar_name": "",
                "summary": "Design review",
                "start_time": "2026-03-14T21:00:00+00:00",
                "end_time": "2026-03-14T22:00:00+00:00",
                "location": "Room 4B",
                "your_answer": "accepted",
                "organizer": "Priya Shah",
                "guests": [
                    "Priya Shah <priya@northwind.io>: accepted",
                    "marcus@acme-corp.com: needs_action",
                ],
                "video_link": "https://meet.google.com/abc",
                "notes": "Agenda: checkout, icons",
                "repeats": True,
            }
        ]

    @pytest.mark.regression
    def test_a_calendar_that_did_not_answer_is_named(self, tools, writer) -> None:
        """Regression: its silence read as a free day."""
        failed = _events_response([]).model_copy(update={"calendars_failed": ["cal-2"]})
        with (
            patch(
                "app.services.calendar_service.get_calendar_events",
                new=AsyncMock(return_value=failed),
            ),
            patch(
                "app.services.calendar_service.get_calendar_metadata_map",
                new=AsyncMock(return_value=({}, {})),
            ),
        ):
            out = tools["CUSTOM_FETCH_EVENTS"](FetchEventsInput(), EXECUTE_REQUEST, AUTH)

        assert out == {"events": [], "has_more": False, "calendars_not_read": ["cal-2"]}

    def test_has_more_defaults_to_false(self, tools, writer) -> None:
        out, _ = self._run(tools, FetchEventsInput(), events=[])
        assert out["has_more"] is False

    def test_metadata_failure_still_streams_display_rows(self, tools, writer) -> None:
        """A raw Google event in the card would throw in the web chat and take the view down."""
        events = [_timed_event("2026-01-01T09:00:00Z", "2026-01-01T10:00:00Z")]
        with patch(f"{MODULE}.log") as logged:
            out, _ = self._run(tools, FetchEventsInput(), events=events, raises_metadata=True)
        assert len(out["events"]) == 1
        writer.assert_called_once_with({"calendar_fetch_data": _display_rows(events)})
        _assert_metadata_failure_logged(logged, "RuntimeError", "down")

    def test_nothing_is_streamed_when_there_are_no_events(self, tools, writer) -> None:
        self._run(tools, FetchEventsInput(), events=[])
        writer.assert_not_called()


# ---------------------------------------------------------------------------
# CUSTOM_FIND_FREE_TIME
# ---------------------------------------------------------------------------


def test_free_time_names_a_calendar_it_did_not_read_to_the_end(tools) -> None:
    partly = _events_response([]).model_copy(
        update={"calendars_failed": ["down"], "calendars_truncated": ["huge"]}
    )
    with (
        patch(f"{MODULE}.get_config", return_value=_IST_CONFIG),
        patch(
            "app.services.calendar_service.get_calendar_events", new=AsyncMock(return_value=partly)
        ),
        patch(
            "app.services.calendar_service.get_calendar_metadata_map",
            new=AsyncMock(return_value=({}, {})),
        ),
    ):
        out = tools["CUSTOM_FIND_FREE_TIME"](
            calendar_models.FindFreeTimeInput(
                time_min="2026-01-15T16:00:00", time_max="2026-01-15T18:00:00"
            ),
            EXECUTE_REQUEST,
            AUTH,
        )

    assert out["calendars_not_read"] == ["down", "huge"]


@pytest.mark.parametrize("bound", ["time_min", "time_max"])
def test_free_time_names_the_bound_it_cannot_read(tools, bound: str) -> None:
    asked = {"time_min": "2026-01-15T16:00:00Z", "time_max": "2026-01-15T18:00:00Z", bound: "noon"}

    with pytest.raises(ValueError, match=f"^Invalid {bound} format: "):
        tools["CUSTOM_FIND_FREE_TIME"](
            calendar_models.FindFreeTimeInput.model_validate(asked), EXECUTE_REQUEST, AUTH
        )


def test_free_time_asked_for_in_another_zone_is_told_in_the_users(tools) -> None:
    names = AsyncMock(return_value=({}, {}))
    with (
        patch(f"{MODULE}.get_config", return_value=_IST_CONFIG),
        patch(
            "app.services.calendar_service.get_calendar_events",
            new=AsyncMock(return_value=_events_response([])),
        ),
        patch("app.services.calendar_service.get_calendar_metadata_map", new=names),
    ):
        out = tools["CUSTOM_FIND_FREE_TIME"](
            calendar_models.FindFreeTimeInput(
                time_min="2026-01-15T10:30:00+00:00", time_max="2026-01-15T12:30:00+00:00"
            ),
            EXECUTE_REQUEST,
            AUTH,
        )

    assert out["free"] == [
        {"start": "2026-01-15T16:00:00+05:30", "end": "2026-01-15T18:00:00+05:30"}
    ]
    names.assert_awaited_once_with("user-42")


def test_free_time_is_told_in_the_users_zone_with_what_takes_the_rest(tools) -> None:
    dentist = _timed_event("2026-01-15T11:00:00Z", "2026-01-15T11:45:00Z", "Dentist", "personal")
    pitch = _event({**_GOOGLE_EVENT, "attendees": [{"self": True, "responseStatus": "declined"}]})
    read = AsyncMock(return_value=_events_response([dentist, pitch]))
    with (
        patch(f"{MODULE}.get_config", return_value=_IST_CONFIG),
        patch("app.services.calendar_service.get_calendar_events", new=read),
        patch(
            "app.services.calendar_service.get_calendar_metadata_map",
            new=AsyncMock(return_value=({}, {"personal": "Personal"})),
        ),
    ):
        out = tools["CUSTOM_FIND_FREE_TIME"](
            calendar_models.FindFreeTimeInput(
                time_min="2026-01-15T16:00:00", time_max="2026-01-15T18:00:00"
            ),
            EXECUTE_REQUEST,
            AUTH,
        )

    assert out["free"] == [
        {"start": "2026-01-15T16:00:00+05:30", "end": "2026-01-15T16:30:00+05:30"},
        {"start": "2026-01-15T17:15:00+05:30", "end": "2026-01-15T18:00:00+05:30"},
    ]
    assert [taken["summary"] for taken in out["taken_by"]] == ["Dentist"]
    assert last_await(read).kwargs == {
        "user_id": "user-42",
        "time_min": "2026-01-15T16:00:00+05:30",
        "time_max": "2026-01-15T18:00:00+05:30",
        "fetch_all": True,
    }


# ---------------------------------------------------------------------------
# CUSTOM_FIND_EVENT
# ---------------------------------------------------------------------------


class TestFindEvent:
    def _run(self, tools, request, *, matching_events, metadata=None, raises_metadata=False):
        metadata_mock = (
            AsyncMock(side_effect=RuntimeError("down"))
            if raises_metadata
            else AsyncMock(return_value=metadata or ({}, {}))
        )
        with (
            patch(
                "app.services.calendar_service.search_calendar_events_native",
                new=AsyncMock(
                    return_value=CalendarSearchResult(
                        query=request.query,
                        matching_events=matching_events,
                        total_matches=len(matching_events),
                        total_events_searched=len(matching_events),
                        searched_calendars=[],
                    )
                ),
            ) as mock_search,
            patch("app.services.calendar_service.get_calendar_metadata_map", new=metadata_mock),
        ):
            out = tools["CUSTOM_FIND_EVENT"](request, EXECUTE_REQUEST, AUTH)
        return out, mock_search

    def test_query_and_bounds_are_forwarded(self, tools, writer) -> None:
        _, mock_search = self._run(
            tools,
            FindEventInput(query="dentist", time_min="2026-01-01T00:00:00Z", time_max=None),
            matching_events=[],
        )
        assert last_await(mock_search).kwargs == {
            "query": "dentist",
            "user_id": "user-42",
            "time_min": "2026-01-01T00:00:00Z",
            "time_max": None,
        }

    @pytest.mark.regression
    def test_bounds_without_an_offset_are_read_in_the_users_zone(self, tools, writer) -> None:
        request = FindEventInput(
            query="dentist", time_min="2026-01-15T00:00:00", time_max="2026-01-16T00:00:00"
        )
        with patch(f"{MODULE}.get_config", return_value=_IST_CONFIG):
            _, mock_search = self._run(tools, request, matching_events=[])
        assert last_await(mock_search).kwargs["time_min"] == "2026-01-15T00:00:00+05:30"
        assert last_await(mock_search).kwargs["time_max"] == "2026-01-16T00:00:00+05:30"

    @pytest.mark.regression
    @pytest.mark.parametrize("field", ["time_min", "time_max"])
    def test_a_bound_that_is_no_time_is_refused_by_name(self, tools, writer, field: str) -> None:
        with pytest.raises(ValueError, match=f"^Invalid {field} format: "):
            self._run(
                tools,
                FindEventInput.model_validate({"query": "x", field: "soon"}),
                matching_events=[],
            )

    def test_returns_what_a_read_returns_and_shows_the_card(self, tools, writer) -> None:
        events = [_timed_event("2026-01-01T09:00:00Z", "2026-01-01T10:00:00Z", "Dentist", "cal-1")]
        out, _ = self._run(
            tools,
            FindEventInput(query="dentist"),
            matching_events=events,
            metadata=({"cal-1": "#00f"}, {"cal-1": "Personal"}),
        )
        assert out == {
            "events": [
                {
                    "id": "",
                    "calendar_id": "cal-1",
                    "calendar_name": "Personal",
                    "summary": "Dentist",
                    "start_time": "2026-01-01T09:00:00Z",
                    "end_time": "2026-01-01T10:00:00Z",
                }
            ]
        }
        [shown] = writer.call_args[0][0]["calendar_fetch_data"]
        assert shown["summary"] == "Dentist"

    def test_no_matches_streams_nothing(self, tools, writer) -> None:
        out, _ = self._run(tools, FindEventInput(query="nope"), matching_events=[])
        assert out == {"events": []}
        writer.assert_not_called()

    def test_metadata_failure_falls_back_to_raw_events(self, tools, writer) -> None:
        events = [_timed_event("2026-01-01T09:00:00Z", "2026-01-01T10:00:00Z")]
        with patch(f"{MODULE}.log") as logged:
            out, _ = self._run(
                tools,
                FindEventInput(query="x"),
                matching_events=events,
                raises_metadata=True,
            )
        assert len(out["events"]) == 1
        assert writer.call_args[0][0] == {"calendar_fetch_data": _display_rows(events)}
        _assert_metadata_failure_logged(logged, "RuntimeError", "down")


# ---------------------------------------------------------------------------
# CUSTOM_GET_EVENT
# ---------------------------------------------------------------------------


class TestGetEvent:
    def test_fetches_each_event_from_the_right_endpoint(self, tools) -> None:
        with patch(f"{MODULE}.proxy_request_sync", return_value={"id": "e1"}) as proxy:
            out = tools["CUSTOM_GET_EVENT"](
                GetEventInput(events=[EventReference(event_id="e1", calendar_id="cal-1")]),
                EXECUTE_REQUEST,
                AUTH,
            )
        assert proxy.call_args.args[0] == ProxyRequest(
            user_id="user-42",
            toolkit="GOOGLECALENDAR",
            endpoint=f"{CALENDAR_API_BASE}/calendars/cal-1/events/e1",
            method="GET",
        )
        assert out["events"] == [{"event_id": "e1", "calendar_id": "cal-1", "event": {"id": "e1"}}]

    def test_partial_failure_reports_the_failed_events(self, tools) -> None:
        # BUG: the `errors` list was built with full detail and then dropped from
        # the response whenever at least one event succeeded, so the agent told
        # the user every event was fetched.
        def side_effect(request: ProxyRequest) -> dict[str, Any]:
            if request.endpoint.endswith("missing"):
                raise AppError(message="Not Found", why="deleted", status_code=404)
            return {"id": "ok"}

        with patch(f"{MODULE}.proxy_request_sync", side_effect=side_effect):
            out = tools["CUSTOM_GET_EVENT"](
                GetEventInput(
                    events=[EventReference(event_id="missing"), EventReference(event_id="ok")]
                ),
                EXECUTE_REQUEST,
                AUTH,
            )

        assert out["events"] == [
            {"event_id": "ok", "calendar_id": "primary", "event": {"id": "ok"}}
        ]
        assert out["not_found"] == [{"event_id": "missing", "calendar_id": "primary"}]
        assert out["errors"] == []

    @pytest.mark.regression
    def test_a_failure_other_than_not_found_is_reported_as_one(self, tools) -> None:
        def side_effect(request: ProxyRequest) -> dict[str, Any]:
            if request.endpoint.endswith("broken"):
                raise AppError(message="GOOGLECALENDAR API error (500)", status_code=500)
            return {"id": "ok"}

        with patch(f"{MODULE}.proxy_request_sync", side_effect=side_effect):
            out = tools["CUSTOM_GET_EVENT"](
                GetEventInput(
                    events=[EventReference(event_id="ok"), EventReference(event_id="broken")]
                ),
                EXECUTE_REQUEST,
                AUTH,
            )

        assert out["not_found"] == []
        assert out["errors"] == [
            {
                "event_id": "broken",
                "calendar_id": "primary",
                "error": "Failed to get: GOOGLECALENDAR API error (500)",
            }
        ]

    @pytest.mark.regression
    def test_an_event_that_no_longer_exists_is_a_not_found_result_not_a_raise(self, tools) -> None:
        """Sentry GAIA-BACKEND-442: a deleted recurring instance raised RuntimeError out of a workflow run."""
        ref = EventReference(event_id="3nm5422n897t4kb7hkesmde7gu_20261130T143000Z")
        with (
            patch(
                f"{MODULE}.proxy_request_sync",
                side_effect=AppError(message="GOOGLECALENDAR API error (404)", status_code=404),
            ),
            patch(f"{MODULE}.log") as logged,
        ):
            out = tools["CUSTOM_GET_EVENT"](GetEventInput(events=[ref]), EXECUTE_REQUEST, AUTH)

        assert out == {
            "events": [],
            "not_found": [{"event_id": ref.event_id, "calendar_id": "primary"}],
            "errors": [],
        }
        logged.error.assert_not_called()

    def test_no_errors_key_noise_on_full_success(self, tools) -> None:
        with patch(f"{MODULE}.proxy_request_sync", return_value={"id": "e1"}):
            out = tools["CUSTOM_GET_EVENT"](
                GetEventInput(events=[EventReference(event_id="e1")]), EXECUTE_REQUEST, AUTH
            )
        assert out["errors"] == []
        assert out["not_found"] == []

    def test_total_failure_raises(self, tools) -> None:
        with patch(
            f"{MODULE}.proxy_request_sync",
            side_effect=AppError(message="Forbidden", why="no access", status_code=403),
        ):
            with pytest.raises(RuntimeError, match="Failed to get events"):
                tools["CUSTOM_GET_EVENT"](
                    GetEventInput(events=[EventReference(event_id="e1")]), EXECUTE_REQUEST, AUTH
                )

    def test_non_apperror_failures_are_not_swallowed(self, tools) -> None:
        with patch(f"{MODULE}.proxy_request_sync", side_effect=ConnectionError("socket closed")):
            with pytest.raises(ConnectionError):
                tools["CUSTOM_GET_EVENT"](
                    GetEventInput(events=[EventReference(event_id="e1")]), EXECUTE_REQUEST, AUTH
                )

    def test_empty_request_is_a_no_op(self, tools) -> None:
        with patch(f"{MODULE}.proxy_request_sync") as proxy:
            out = tools["CUSTOM_GET_EVENT"](GetEventInput(events=[]), EXECUTE_REQUEST, AUTH)
        proxy.assert_not_called()
        assert out["events"] == []

    def test_percent_encodes_calendar_id_with_reserved_chars(self, tools) -> None:
        # Google calendar IDs like "user@group.calendar.google.com" contain '@'/'#', which break
        # the URL path unencoded (same bug as calendar_service.py, fixed at the root by routing
        # every endpoint through calendar_events_endpoint()).
        with patch(f"{MODULE}.proxy_request_sync", return_value={"id": "e1"}) as proxy:
            tools["CUSTOM_GET_EVENT"](
                GetEventInput(
                    events=[
                        EventReference(
                            event_id="e1",
                            calendar_id="user@group.calendar.google.com",
                        )
                    ]
                ),
                EXECUTE_REQUEST,
                AUTH,
            )
        endpoint = proxy.call_args.args[0].endpoint
        assert "user@group.calendar.google.com" not in endpoint
        assert endpoint.endswith("/calendars/user%40group.calendar.google.com/events/e1")


# ---------------------------------------------------------------------------
# CUSTOM_DELETE_EVENT
# ---------------------------------------------------------------------------


class TestDeleteEvent:
    def test_only_the_writes_that_reached_google_tell_the_users_clients(self, tools) -> None:
        def google(request: ProxyRequest) -> dict[str, str]:
            if request.endpoint.endswith("gone"):
                raise AppError(message="Not Found", why="deleted", status_code=404)
            return {"id": "e1"}

        with (
            patch(f"{MODULE}.proxy_request_sync", side_effect=google),
            patch(
                f"{MODULE}.calendar_service.announce_calendar_changed", new_callable=AsyncMock
            ) as announce,
        ):
            tools["CUSTOM_DELETE_EVENT"](
                DeleteEventInput(
                    events=[EventReference(event_id="e1"), EventReference(event_id="gone")]
                ),
                EXECUTE_REQUEST,
                AUTH,
            )
            tools["CUSTOM_GET_EVENT"](
                GetEventInput(events=[EventReference(event_id="e1")]), EXECUTE_REQUEST, AUTH
            )

        announce.assert_awaited_once_with("user-42")

    def test_deletes_each_event(self, tools) -> None:
        with patch(f"{MODULE}.proxy_request_sync", return_value=None) as proxy:
            out = tools["CUSTOM_DELETE_EVENT"](
                DeleteEventInput(events=[EventReference(event_id="e1", calendar_id="cal-1")]),
                EXECUTE_REQUEST,
                AUTH,
            )
        assert proxy.call_args.args[0] == ProxyRequest(
            user_id="user-42",
            toolkit="GOOGLECALENDAR",
            endpoint=f"{CALENDAR_API_BASE}/calendars/cal-1/events/e1",
            method="DELETE",
            query={"sendUpdates": "all"},
        )
        assert out["deleted"] == [{"event_id": "e1", "calendar_id": "cal-1"}]

    @pytest.mark.parametrize("send_updates", ["all", "externalOnly", "none"])
    def test_attendees_are_notified_of_the_cancellation(self, tools, send_updates: str) -> None:
        # BUG: DeleteEventInput.send_updates is advertised to the model in the
        # tool docstring but was never forwarded, so Google defaulted to
        # sendUpdates=none — cancelling a meeting never told the attendees.
        with patch(f"{MODULE}.proxy_request_sync", return_value=None) as proxy:
            tools["CUSTOM_DELETE_EVENT"](
                DeleteEventInput(events=[EventReference(event_id="e1")], send_updates=send_updates),
                EXECUTE_REQUEST,
                AUTH,
            )
        assert proxy.call_args.args[0].query == {"sendUpdates": send_updates}

    def test_partial_failure_reports_the_failed_deletes(self, tools) -> None:
        # BUG: same swallowed-`errors` defect as CUSTOM_GET_EVENT. Reporting a
        # delete as successful when it failed is the worse half of the bug: the
        # user believes the event is gone.
        def side_effect(request: ProxyRequest) -> None:
            if request.endpoint.endswith("locked"):
                raise AppError(message="Forbidden", why="read-only calendar", status_code=403)
            if request.endpoint.endswith("gone"):
                raise AppError(message="Gone", why="deleted", status_code=410)

        with patch(f"{MODULE}.proxy_request_sync", side_effect=side_effect):
            out = tools["CUSTOM_DELETE_EVENT"](
                DeleteEventInput(
                    events=[
                        EventReference(event_id="gone"),
                        EventReference(event_id="ok"),
                        EventReference(event_id="locked"),
                    ]
                ),
                EXECUTE_REQUEST,
                AUTH,
            )

        assert out["deleted"] == [{"event_id": "ok", "calendar_id": "primary"}]
        assert out["not_found"] == [{"event_id": "gone", "calendar_id": "primary"}]
        assert out["errors"] == [
            {
                "event_id": "locked",
                "calendar_id": "primary",
                "error": "Failed to delete: Forbidden",
            }
        ]

    def test_a_gone_event_beside_a_failed_delete_is_a_partial_result(self, tools) -> None:
        def side_effect(request: ProxyRequest) -> None:
            if request.endpoint.endswith("locked"):
                raise AppError(message="Forbidden", why="read-only calendar", status_code=403)
            raise AppError(message="Gone", why="deleted", status_code=404)

        with patch(f"{MODULE}.proxy_request_sync", side_effect=side_effect):
            out = tools["CUSTOM_DELETE_EVENT"](
                DeleteEventInput(
                    events=[EventReference(event_id="gone"), EventReference(event_id="locked")]
                ),
                EXECUTE_REQUEST,
                AUTH,
            )

        assert out == {
            "deleted": [],
            "not_found": [{"event_id": "gone", "calendar_id": "primary"}],
            "errors": [
                {
                    "event_id": "locked",
                    "calendar_id": "primary",
                    "error": "Failed to delete: Forbidden",
                }
            ],
        }

    @pytest.mark.regression
    @pytest.mark.parametrize("status", [404, 410])
    def test_an_event_already_gone_is_reported_not_found_not_raised(
        self, tools, status: int
    ) -> None:
        with patch(
            f"{MODULE}.proxy_request_sync",
            side_effect=AppError(message="Gone", why="deleted", status_code=status),
        ):
            out = tools["CUSTOM_DELETE_EVENT"](
                DeleteEventInput(events=[EventReference(event_id="e1")]), EXECUTE_REQUEST, AUTH
            )

        assert out == {
            "deleted": [],
            "not_found": [{"event_id": "e1", "calendar_id": "primary"}],
            "errors": [],
        }

    def test_total_failure_raises(self, tools) -> None:
        with patch(
            f"{MODULE}.proxy_request_sync",
            side_effect=AppError(message="Forbidden", why="nope", status_code=403),
        ):
            with pytest.raises(RuntimeError, match="Failed to delete events"):
                tools["CUSTOM_DELETE_EVENT"](
                    DeleteEventInput(events=[EventReference(event_id="e1")]), EXECUTE_REQUEST, AUTH
                )

    def test_percent_encodes_calendar_id_with_reserved_chars(self, tools) -> None:
        with patch(f"{MODULE}.proxy_request_sync", return_value=None) as proxy:
            tools["CUSTOM_DELETE_EVENT"](
                DeleteEventInput(
                    events=[
                        EventReference(
                            event_id="e1",
                            calendar_id="#contacts@group.v.calendar.google.com",
                        )
                    ]
                ),
                EXECUTE_REQUEST,
                AUTH,
            )
        endpoint = proxy.call_args.args[0].endpoint
        assert "#contacts@group.v.calendar.google.com" not in endpoint
        assert endpoint.endswith("/calendars/%23contacts%40group.v.calendar.google.com/events/e1")


# ---------------------------------------------------------------------------
# CUSTOM_PATCH_EVENT
# ---------------------------------------------------------------------------


class TestPatchEvent:
    def test_only_supplied_fields_are_patched(self, tools) -> None:
        with patch(f"{MODULE}.proxy_request_sync", return_value={"id": "e1"}) as proxy:
            out = tools["CUSTOM_PATCH_EVENT"](
                PatchEventInput(event_id="e1", calendar_id="cal-1", summary="New title"),
                EXECUTE_REQUEST,
                AUTH,
            )
        assert proxy.call_args.args[0] == ProxyRequest(
            user_id="user-42",
            toolkit="GOOGLECALENDAR",
            endpoint=f"{CALENDAR_API_BASE}/calendars/cal-1/events/e1",
            method="PATCH",
            body={"summary": "New title"},
            query={"sendUpdates": "all"},
        )
        assert out == {"event": {"id": "e1"}}

    def test_all_fields_are_mapped_to_the_google_shape(self, tools) -> None:
        with patch(f"{MODULE}.proxy_request_sync", return_value={}) as proxy:
            tools["CUSTOM_PATCH_EVENT"](
                PatchEventInput(
                    event_id="e1",
                    summary="S",
                    description="D",
                    location="L",
                    start_datetime="2026-01-15T10:00:00Z",
                    end_datetime="2026-01-15T11:00:00Z",
                    attendees=["a@b.com", "c@d.com"],
                    send_updates="none",
                ),
                EXECUTE_REQUEST,
                AUTH,
            )
        assert proxy.call_args.args[0].body == {
            "summary": "S",
            "description": "D",
            "location": "L",
            "start": {"dateTime": "2026-01-15T10:00:00Z"},
            "end": {"dateTime": "2026-01-15T11:00:00Z"},
            "attendees": [{"email": "a@b.com"}, {"email": "c@d.com"}],
        }
        assert proxy.call_args.args[0].query == {"sendUpdates": "none"}

    @pytest.mark.regression
    def test_a_time_without_an_offset_is_read_in_the_users_zone(self, tools) -> None:
        with (
            patch(f"{MODULE}.get_config", return_value=_IST_CONFIG),
            patch(f"{MODULE}.proxy_request_sync", return_value={}) as proxy,
        ):
            tools["CUSTOM_PATCH_EVENT"](
                PatchEventInput(
                    event_id="e1",
                    start_datetime="2026-01-15T10:00:00",
                    end_datetime="2026-01-15T11:00:00",
                ),
                EXECUTE_REQUEST,
                AUTH,
            )
        assert proxy.call_args.args[0].body == {
            "start": {"dateTime": "2026-01-15T10:00:00+05:30"},
            "end": {"dateTime": "2026-01-15T11:00:00+05:30"},
        }

    @pytest.mark.regression
    @pytest.mark.parametrize("field", ["start_datetime", "end_datetime"])
    @pytest.mark.parametrize(
        ("value", "message"),
        [
            ("2026-01-15T10:00:00", "{} has no UTC offset and no home timezone is configured: "),
            ("tomorrow", "Invalid {} format: "),
        ],
    )
    def test_a_time_google_would_refuse_never_reaches_it(
        self, tools, field: str, value: str, message: str
    ) -> None:
        with (
            patch(f"{MODULE}.get_config", return_value={"configurable": {}}),
            patch(f"{MODULE}.proxy_request_sync") as proxy,
            pytest.raises(ValueError, match=f"^{re.escape(message.format(field))}"),
        ):
            tools["CUSTOM_PATCH_EVENT"](
                PatchEventInput.model_validate({"event_id": "e1", field: value}),
                EXECUTE_REQUEST,
                AUTH,
            )
        proxy.assert_not_called()

    @pytest.mark.regression
    @pytest.mark.parametrize(
        ("was", "moved", "body"),
        [
            pytest.param(
                {
                    "start": {"dateTime": "2026-01-15T15:30:00+00:00", "timeZone": "UTC"},
                    "end": {"dateTime": "2026-01-15T16:15:00+00:00", "timeZone": "UTC"},
                },
                "2026-01-15T10:00:00+00:00",
                {
                    "start": {"dateTime": "2026-01-15T10:00:00+00:00", "timeZone": "UTC"},
                    "end": {"dateTime": "2026-01-15T10:45:00+00:00", "timeZone": "UTC"},
                },
                id="timed",
            ),
            pytest.param(
                {"start": {"date": "2026-01-15"}, "end": {"date": "2026-01-17"}},
                "2026-01-20",
                {"start": {"date": "2026-01-20"}, "end": {"date": "2026-01-22"}},
                id="whole days",
            ),
            pytest.param(
                {"start": {"date": "2026-01-15"}, "end": {"date": "2026-01-16"}},
                "2026-01-15T10:00:00+00:00",
                {
                    "start": {"date": None, "dateTime": "2026-01-15T10:00:00+00:00"},
                    "end": {"date": None, "dateTime": "2026-01-15T10:30:00+00:00"},
                },
                id="a whole day given a time",
            ),
        ],
    )
    def test_a_new_start_alone_moves_the_event_and_keeps_its_length(
        self, tools, was: dict[str, Any], moved: str, body: dict[str, Any]
    ) -> None:
        """Regression: Google kept the old end, so an event moved earlier grew and one moved later was refused."""
        with patch(f"{MODULE}.proxy_request_sync", side_effect=[{"id": "e1", **was}, {}]) as proxy:
            tools["CUSTOM_PATCH_EVENT"](
                PatchEventInput(event_id="e1", start_datetime=moved), EXECUTE_REQUEST, AUTH
            )
        assert proxy.call_args.args[0].body == body

    def test_a_new_last_day_is_written_as_the_day_after_it(self, tools) -> None:
        was = {"start": {"date": "2026-01-15"}, "end": {"date": "2026-01-16"}}
        with patch(f"{MODULE}.proxy_request_sync", side_effect=[{"id": "e1", **was}, {}]) as proxy:
            tools["CUSTOM_PATCH_EVENT"](
                PatchEventInput(event_id="e1", end_datetime="2026-01-17"), EXECUTE_REQUEST, AUTH
            )

        read, written = (call.args[0] for call in proxy.call_args_list)
        assert written.body == {"end": {"date": "2026-01-18"}}
        assert (read.method, read.user_id, read.toolkit, read.endpoint) == (
            "GET",
            written.user_id,
            written.toolkit,
            written.endpoint,
        )
        assert (read.user_id, read.body) == ("user-42", None)

    @pytest.mark.regression
    def test_a_guest_who_stays_keeps_their_answer(self, tools) -> None:
        """Regression: inviting one more reset everyone's answer, the user's own too."""
        with patch(f"{MODULE}.proxy_request_sync", side_effect=[_GOOGLE_EVENT, {}]) as proxy:
            tools["CUSTOM_PATCH_EVENT"](
                PatchEventInput(event_id="design", attendees=["Priya@northwind.io", "omar@x.io"]),
                EXECUTE_REQUEST,
                AUTH,
            )
        assert proxy.call_args.args[0].body == {
            "attendees": [
                {"email": "me@acme-corp.com", "self": True, "responseStatus": "accepted"},
                {
                    "email": "priya@northwind.io",
                    "displayName": "Priya Shah",
                    "responseStatus": "accepted",
                },
                {"email": "omar@x.io"},
            ]
        }

    def test_explicit_empty_values_are_still_patched(self, tools) -> None:
        # "" is a deliberate clear, not "unset" — only None means "leave alone".
        with patch(f"{MODULE}.proxy_request_sync", return_value={}) as proxy:
            tools["CUSTOM_PATCH_EVENT"](
                PatchEventInput(event_id="e1", description="", location="", attendees=[]),
                EXECUTE_REQUEST,
                AUTH,
            )
        assert proxy.call_args.args[0].body == {
            "description": "",
            "location": "",
            "attendees": [],
        }

    def test_proxy_errors_propagate(self, tools) -> None:
        with patch(
            f"{MODULE}.proxy_request_sync",
            side_effect=AppError(message="Not Found", why="gone", status_code=404),
        ):
            with pytest.raises(AppError):
                tools["CUSTOM_PATCH_EVENT"](
                    PatchEventInput(event_id="e1", summary="x"), EXECUTE_REQUEST, AUTH
                )

    def test_percent_encodes_calendar_id_with_reserved_chars(self, tools) -> None:
        with patch(f"{MODULE}.proxy_request_sync", return_value={"id": "e1"}) as proxy:
            tools["CUSTOM_PATCH_EVENT"](
                PatchEventInput(
                    event_id="e1",
                    calendar_id="user@group.calendar.google.com",
                    summary="New title",
                ),
                EXECUTE_REQUEST,
                AUTH,
            )
        endpoint = proxy.call_args.args[0].endpoint
        assert "user@group.calendar.google.com" not in endpoint
        assert endpoint.endswith("/calendars/user%40group.calendar.google.com/events/e1")


# ---------------------------------------------------------------------------
# CUSTOM_ADD_RECURRENCE
# ---------------------------------------------------------------------------


class TestAddRecurrence:
    def _run(self, tools, request):
        existing = {"id": "e1", "summary": "Standup"}
        with patch(
            f"{MODULE}.proxy_request_sync", side_effect=[existing, {"id": "e1", "updated": True}]
        ) as proxy:
            out = tools["CUSTOM_ADD_RECURRENCE"](request, EXECUTE_REQUEST, AUTH)
        return out, proxy

    def test_reads_then_writes_the_same_event(self, tools) -> None:
        out, proxy = self._run(
            tools, AddRecurrenceInput(event_id="e1", calendar_id="cal-1", frequency="DAILY")
        )
        endpoint = f"{CALENDAR_API_BASE}/calendars/cal-1/events/e1"
        assert [c.args[0] for c in proxy.call_args_list] == [
            ProxyRequest(
                user_id="user-42", toolkit="GOOGLECALENDAR", endpoint=endpoint, method="GET"
            ),
            ProxyRequest(
                user_id="user-42",
                toolkit="GOOGLECALENDAR",
                endpoint=endpoint,
                method="PUT",
                body={"id": "e1", "summary": "Standup", "recurrence": ["RRULE:FREQ=DAILY"]},
            ),
        ]
        assert out["event"] == {"id": "e1", "updated": True}
        assert out["recurrence_rule"] == "RRULE:FREQ=DAILY"

    @pytest.mark.parametrize(
        "kwargs,expected",
        [
            ({"frequency": "WEEKLY"}, "RRULE:FREQ=WEEKLY"),
            ({"frequency": "DAILY", "interval": 1}, "RRULE:FREQ=DAILY"),
            ({"frequency": "DAILY", "interval": 3}, "RRULE:FREQ=DAILY;INTERVAL=3"),
            ({"frequency": "DAILY", "count": 5}, "RRULE:FREQ=DAILY;COUNT=5"),
            (
                {"frequency": "DAILY", "until_date": "2026-12-31"},
                "RRULE:FREQ=DAILY;UNTIL=20261231",
            ),
            (
                {"frequency": "WEEKLY", "by_day": ["MO", "WE", "FR"]},
                "RRULE:FREQ=WEEKLY;BYDAY=MO,WE,FR",
            ),
            (
                {"frequency": "WEEKLY", "interval": 2, "count": 4, "by_day": ["TU"]},
                "RRULE:FREQ=WEEKLY;INTERVAL=2;COUNT=4;BYDAY=TU",
            ),
        ],
    )
    def test_rrule_assembly(self, tools, kwargs: dict[str, Any], expected: str) -> None:
        out, _ = self._run(tools, AddRecurrenceInput(event_id="e1", **kwargs))
        assert out["recurrence_rule"] == expected

    def test_count_zero_is_omitted_not_emitted(self, tools) -> None:
        out, _ = self._run(tools, AddRecurrenceInput(event_id="e1", frequency="DAILY", count=0))
        assert "COUNT" not in out["recurrence_rule"]

    def test_failure_to_read_the_event_aborts_before_writing(self, tools) -> None:
        with patch(
            f"{MODULE}.proxy_request_sync",
            side_effect=AppError(message="Not Found", why="gone", status_code=404),
        ) as proxy:
            with pytest.raises(AppError):
                tools["CUSTOM_ADD_RECURRENCE"](
                    AddRecurrenceInput(event_id="e1", frequency="DAILY"), EXECUTE_REQUEST, AUTH
                )
        assert proxy.call_count == 1

    def test_percent_encodes_calendar_id_with_reserved_chars(self, tools) -> None:
        out, proxy = self._run(
            tools,
            AddRecurrenceInput(
                event_id="e1",
                calendar_id="#contacts@group.v.calendar.google.com",
                frequency="DAILY",
            ),
        )
        endpoint = proxy.call_args_list[0].args[0].endpoint
        assert "#contacts@group.v.calendar.google.com" not in endpoint
        assert endpoint.endswith("/calendars/%23contacts%40group.v.calendar.google.com/events/e1")
        assert out["event"] == {"id": "e1", "updated": True}


# ---------------------------------------------------------------------------
# CUSTOM_CREATE_EVENT
# ---------------------------------------------------------------------------


class TestCreateEvent:
    def _run(self, tools, request, *, metadata=None, raises_metadata=False, created=None):
        metadata_mock = (
            AsyncMock(side_effect=RuntimeError("down"))
            if raises_metadata
            else AsyncMock(return_value=metadata or ({}, {}))
        )
        with (
            patch("app.services.calendar_service.get_calendar_metadata_map", new=metadata_mock),
            patch(
                f"{MODULE}.proxy_request_sync",
                return_value=created or {"id": "evt-1", "htmlLink": "https://cal/evt-1"},
            ) as proxy,
        ):
            out = tools["CUSTOM_CREATE_EVENT"](request, EXECUTE_REQUEST, AUTH)
        return out, proxy

    # -- all-day ----------------------------------------------------------

    def test_all_day_end_date_is_exclusive(self, tools, writer) -> None:
        # BUG: end.date was the same day as start.date. Google Calendar treats all-day end.date as
        # exclusive and rejects an empty range with HTTP 400, so every all-day event the agent
        # created failed. The rest of the codebase (calendar_service.create_calendar_event) already uses start + 1 day.
        _, proxy = self._run(
            tools,
            CreateEventInput(
                events=[
                    SingleEventInput(
                        summary="Holiday", start_datetime="2026-01-15T00:00:00", is_all_day=True
                    )
                ],
            ),
        )
        body = proxy.call_args.args[0].body
        assert body["start"] == {"date": "2026-01-15"}
        assert body["end"] == {"date": "2026-01-16"}

    def test_all_day_end_date_crosses_month_and_year_boundaries(self, tools, writer) -> None:
        _, proxy = self._run(
            tools,
            CreateEventInput(
                events=[
                    SingleEventInput(
                        summary="NYE", start_datetime="2026-12-31T00:00:00", is_all_day=True
                    )
                ],
            ),
        )
        assert proxy.call_args.args[0].body["end"] == {"date": "2027-01-01"}

    def test_all_day_end_datetime_is_the_inclusive_last_day(self, tools, writer) -> None:
        _, proxy = self._run(
            tools,
            CreateEventInput(
                events=[
                    SingleEventInput(
                        summary="Trip",
                        start_datetime="2026-01-15T00:00:00",
                        end_datetime="2026-01-17T00:00:00",
                        is_all_day=True,
                    )
                ],
            ),
        )
        body = proxy.call_args.args[0].body
        assert body["start"] == {"date": "2026-01-15"}
        assert body["end"] == {"date": "2026-01-18"}

    # -- timezone handling -------------------------------------------------

    def test_aware_start_is_preserved_verbatim(self, tools, writer) -> None:
        with patch(
            f"{MODULE}.get_config", return_value={"configurable": {"user_timezone": "+09:00"}}
        ):
            _, proxy = self._run(
                tools,
                CreateEventInput(
                    events=[
                        SingleEventInput(
                            summary="Call",
                            start_datetime="2026-01-15T10:00:00+05:30",
                            end_datetime="2026-01-15T11:00:00+05:30",
                        )
                    ],
                ),
            )
        body = proxy.call_args.args[0].body
        assert body["start"] == {"dateTime": "2026-01-15T10:00:00+05:30"}
        assert body["end"] == {"dateTime": "2026-01-15T11:00:00+05:30"}

    def test_naive_start_is_stamped_with_the_users_timezone(self, tools, writer) -> None:
        with patch(
            f"{MODULE}.get_config", return_value={"configurable": {"user_timezone": "+05:30"}}
        ):
            _, proxy = self._run(
                tools,
                CreateEventInput(
                    events=[SingleEventInput(summary="Call", start_datetime="2026-01-15T10:00:00")],
                ),
            )
        body = proxy.call_args.args[0].body
        assert body["start"] == {"dateTime": "2026-01-15T10:00:00+05:30"}
        assert body["end"] == {"dateTime": "2026-01-15T10:30:00+05:30"}

    def test_naive_start_without_a_configured_timezone_is_rejected(self, tools, writer) -> None:
        # BUG (production ap_8ded): deliberate reversal of the old always-send-naive
        # behavior — Google 400s a naked wall time, so posting it can only fail after
        # approval. Reject with a clear error; the model adds an explicit offset.
        with patch(f"{MODULE}.get_config", return_value={"configurable": {}}):
            with pytest.raises(ValueError, match="no UTC offset"):
                self._run(
                    tools,
                    CreateEventInput(
                        events=[
                            SingleEventInput(summary="Call", start_datetime="2026-01-15T10:00:00")
                        ],
                    ),
                )

    def test_naive_end_is_stamped_and_may_cross_midnight(self, tools, writer) -> None:
        with patch(
            f"{MODULE}.get_config",
            return_value={"configurable": {"user_timezone": "+05:30"}},
        ):
            _, proxy = self._run(
                tools,
                CreateEventInput(
                    events=[
                        SingleEventInput(
                            summary="Workshop",
                            start_datetime="2026-01-15T23:00:00",
                            end_datetime="2026-01-16T01:30:00",
                        )
                    ],
                ),
            )
        body = proxy.call_args.args[0].body
        assert body["start"] == {"dateTime": "2026-01-15T23:00:00+05:30"}
        assert body["end"] == {"dateTime": "2026-01-16T01:30:00+05:30"}

    async def test_an_off_graph_call_with_no_stored_zone_is_rejected_not_booked_at_utc(
        self, tools, writer
    ) -> None:
        user = UserDocument.model_validate({"email": "user@example.com", "timezone": None})
        naive = CreateEventInput(
            events=[SingleEventInput(summary="Call", start_datetime="2026-01-15T10:00:00")],
        )
        with patch("app.memory.user_time.user_repository.get", new=AsyncMock(return_value=user)):
            config = await dispatch_config_for(AUTH["user_id"])
        with patch(f"{MODULE}.get_config", return_value=config):
            with pytest.raises(ValueError, match=re.escape(_NO_ZONE_FAILURE)):
                await asyncio.to_thread(self._run, tools, naive)

    @pytest.mark.regression
    def test_a_naive_end_is_stamped_even_when_the_start_is_aware(self, tools, writer) -> None:
        with patch(
            f"{MODULE}.get_config", return_value={"configurable": {"user_timezone": "+09:00"}}
        ):
            _, proxy = self._run(
                tools,
                CreateEventInput(
                    events=[
                        SingleEventInput(
                            summary="Call",
                            start_datetime="2026-01-15T10:00:00+05:30",
                            end_datetime="2026-01-15T20:00:00",
                        )
                    ],
                ),
            )
        body = proxy.call_args.args[0].body
        assert body["start"] == {"dateTime": "2026-01-15T10:00:00+05:30"}
        assert body["end"] == {"dateTime": "2026-01-15T20:00:00+09:00"}

    def test_a_rejected_draft_does_not_stop_the_drafts_after_it(self, tools, writer) -> None:
        out, proxy = self._run(
            tools,
            CreateEventInput(
                events=[
                    SingleEventInput(summary="Bad", start_datetime="not a date"),
                    SingleEventInput(
                        summary="Good",
                        start_datetime="2026-01-15T10:00:00+05:30",
                        end_datetime="2026-01-15T11:00:00+05:30",
                    ),
                ],
            ),
        )
        assert proxy.call_args.args[0].body["summary"] == "Good"
        assert [e["summary"] for e in out["created_events"]] == ["Good"]
        assert [(e["index"], e["summary"]) for e in out["errors"]] == [(0, "Bad")]

    def test_an_event_that_ends_when_it_starts_is_rejected(self, tools, writer) -> None:
        with pytest.raises(ValueError, match=re.escape(_EMPTY_RANGE_FAILURE)):
            self._run(
                tools,
                CreateEventInput(
                    events=[
                        SingleEventInput(
                            summary="Call",
                            start_datetime="2026-01-15T10:00:00+05:30",
                            end_datetime="2026-01-15T10:00:00+05:30",
                        )
                    ],
                ),
            )

    @pytest.mark.regression
    def test_explicit_end_is_the_event_end_no_default_padding(self, tools, writer) -> None:
        # BUG: length came from a duration_minutes that defaulted to 30 and was
        # added on top, so a 2-hour event (23:00) ended at 01:30 not 01:00.
        with patch(
            f"{MODULE}.get_config",
            return_value={"configurable": {"user_timezone": "+05:30"}},
        ):
            _, proxy = self._run(
                tools,
                CreateEventInput(
                    events=[
                        SingleEventInput(
                            summary="Meet with Aryan",
                            start_datetime="2026-09-22T23:00:00+05:30",
                            end_datetime="2026-09-23T01:00:00+05:30",
                        )
                    ],
                ),
            )
        assert proxy.call_args.args[0].body["end"] == {"dateTime": "2026-09-23T01:00:00+05:30"}

    def test_missing_end_defaults_to_a_thirty_minute_event(self, tools, writer) -> None:
        with patch(
            f"{MODULE}.get_config",
            return_value={"configurable": {"user_timezone": "+05:30"}},
        ):
            _, proxy = self._run(
                tools,
                CreateEventInput(
                    events=[
                        SingleEventInput(
                            summary="Quick sync",
                            start_datetime="2026-01-15T10:00:00+05:30",
                        )
                    ],
                ),
            )
        assert proxy.call_args.args[0].body["end"] == {"dateTime": "2026-01-15T10:30:00+05:30"}

    def test_end_before_start_is_rejected(self, tools, writer) -> None:
        with pytest.raises(ValueError, match="after start_datetime"):
            self._run(
                tools,
                CreateEventInput(
                    events=[
                        SingleEventInput(
                            summary="Backwards",
                            start_datetime="2026-01-15T10:00:00+05:30",
                            end_datetime="2026-01-15T09:00:00+05:30",
                        )
                    ],
                ),
            )

    def test_invalid_end_datetime_is_rejected(self, tools, writer) -> None:
        with pytest.raises(ValueError, match="Invalid end_datetime"):
            self._run(
                tools,
                CreateEventInput(
                    events=[
                        SingleEventInput(
                            summary="Bad end",
                            start_datetime="2026-01-15T10:00:00+05:30",
                            end_datetime="not-a-date",
                        )
                    ],
                ),
            )

    # -- optional fields ---------------------------------------------------

    def test_optional_fields_are_only_sent_when_set(self, tools, writer) -> None:
        with patch(
            f"{MODULE}.get_config",
            return_value={"configurable": {"user_timezone": "+05:30"}},
        ):
            _, proxy = self._run(
                tools,
                CreateEventInput(
                    events=[SingleEventInput(summary="Bare", start_datetime="2026-01-15T10:00:00")],
                ),
            )
        assert set(proxy.call_args.args[0].body) == {"summary", "start", "end"}

    def test_meeting_room_requests_a_conference(self, tools, writer) -> None:
        with (
            patch(
                f"{MODULE}.get_config",
                return_value={"configurable": {"user_timezone": "+05:30"}},
            ),
            patch(f"{MODULE}.datetime", _FrozenDatetime),
        ):
            _, proxy = self._run(
                tools,
                CreateEventInput(
                    events=[
                        SingleEventInput(
                            summary="Sync",
                            start_datetime="2026-01-15T10:00:00",
                            description="notes",
                            location="Room 3",
                            attendees=["a@b.com"],
                            create_meeting_room=True,
                        )
                    ],
                ),
            )
        body = proxy.call_args.args[0].body
        assert body["description"] == "notes"
        assert body["location"] == "Room 3"
        assert body["attendees"] == [{"email": "a@b.com"}]
        assert body["conferenceData"]["createRequest"]["conferenceSolutionKey"] == {
            "type": "hangoutsMeet"
        }
        assert proxy.call_args.args[0].query == {
            "sendUpdates": "all",
            "conferenceDataVersion": "1",
        }

    def test_no_conference_version_without_a_meeting_room(self, tools, writer) -> None:
        with patch(
            f"{MODULE}.get_config",
            return_value={"configurable": {"user_timezone": "+05:30"}},
        ):
            _, proxy = self._run(
                tools,
                CreateEventInput(
                    events=[SingleEventInput(summary="X", start_datetime="2026-01-15T10:00:00")],
                ),
            )
        assert proxy.call_args.args[0] == ProxyRequest(
            user_id="user-42",
            toolkit="GOOGLECALENDAR",
            endpoint=f"{CALENDAR_API_BASE}/calendars/primary/events",
            method="POST",
            body={
                "summary": "X",
                "start": {"dateTime": "2026-01-15T10:00:00+05:30"},
                "end": {"dateTime": "2026-01-15T10:30:00+05:30"},
            },
            query={"sendUpdates": "all"},
        )

    # -- immediate creation ------------------------------------------

    def test_created_events_are_summarised_and_streamed(self, tools, writer) -> None:
        with patch(
            f"{MODULE}.get_config",
            return_value={"configurable": {"user_timezone": "+05:30"}},
        ):
            out, proxy = self._run(
                tools,
                CreateEventInput(
                    events=[
                        SingleEventInput(
                            summary="Sync",
                            start_datetime="2026-01-15T10:00:00",
                            calendar_id="cal-1",
                        )
                    ],
                ),
                metadata=({"cal-1": "#ff0000"}, {"cal-1": "Team"}),
            )
        assert proxy.call_args.args[0].endpoint == f"{CALENDAR_API_BASE}/calendars/cal-1/events"
        assert out["created"] is True
        assert out["created_events"] == [
            {
                "index": 0,
                "summary": "Sync",
                "event_id": "evt-1",
                "calendar_id": "cal-1",
                "link": "https://cal/evt-1",
                "start": {"dateTime": "2026-01-15T10:00:00+05:30"},
                "end": {"dateTime": "2026-01-15T10:30:00+05:30"},
            }
        ]
        assert writer.call_args[0][0] == {
            "calendar_fetch_data": [
                {
                    "summary": "Sync",
                    "start_time": "2026-01-15T10:00:00+05:30",
                    "end_time": "2026-01-15T10:30:00+05:30",
                    "calendar_name": "Team",
                    "background_color": "#ff0000",
                }
            ]
        }

    def test_percent_encodes_calendar_id_with_reserved_chars(self, tools, writer) -> None:
        with patch(
            f"{MODULE}.get_config",
            return_value={"configurable": {"user_timezone": "+05:30"}},
        ):
            _, proxy = self._run(
                tools,
                CreateEventInput(
                    events=[
                        SingleEventInput(
                            summary="Sync",
                            start_datetime="2026-01-15T10:00:00",
                            calendar_id="user@group.calendar.google.com",
                        )
                    ],
                ),
                metadata=({"user@group.calendar.google.com": "#ff0000"}, {}),
            )
        endpoint = proxy.call_args.args[0].endpoint
        assert "user@group.calendar.google.com" not in endpoint
        assert endpoint.endswith("/calendars/user%40group.calendar.google.com/events")

    # -- draft path --------------------------------------------------------

    # -- draft path removed: creation is immediate, the approval card is the
    # confirmation. These tests pin the immediate path's metadata handling. --

    def test_immediate_path_uses_shared_default_color(self, tools, writer) -> None:
        # BUG (kept pinned through the draft removal): this path hardcoded
        # "#4285f4", disagreeing with DEFAULT_CALENDAR_COLOR, which
        # calendar_service and the frontend both use.
        with patch(
            f"{MODULE}.get_config",
            return_value={"configurable": {"user_timezone": "+05:30"}},
        ):
            out, _ = self._run(
                tools,
                CreateEventInput(
                    events=[
                        SingleEventInput(
                            summary="Sync",
                            start_datetime="2026-01-15T10:00:00",
                            calendar_id="unmapped",
                        )
                    ],
                ),
            )
        # A minimal event creates with defaults and no optional keys — pinned
        # whole so the fallback color/name are both caught.
        assert out["created_events"][0]["calendar_id"] == "unmapped"
        assert writer.call_args[0][0]["calendar_fetch_data"][0]["background_color"] == (
            DEFAULT_CALENDAR_COLOR
        )

    def test_immediate_path_falls_back_to_the_shared_default_color(self, tools, writer) -> None:
        with patch(
            f"{MODULE}.get_config",
            return_value={"configurable": {"user_timezone": "+05:30"}},
        ):
            self._run(
                tools,
                CreateEventInput(
                    events=[
                        SingleEventInput(
                            summary="Sync",
                            start_datetime="2026-01-15T10:00:00",
                            calendar_id="unmapped",
                        )
                    ],
                ),
            )
        streamed = writer.call_args[0][0]["calendar_fetch_data"][0]
        assert streamed["background_color"] == DEFAULT_CALENDAR_COLOR
        assert streamed["calendar_name"] == ""

    def test_immediate_uses_calendar_metadata_when_available(self, tools, writer) -> None:
        with patch(
            f"{MODULE}.get_config",
            return_value={"configurable": {"user_timezone": "+05:30"}},
        ):
            out, _ = self._run(
                tools,
                CreateEventInput(
                    events=[
                        SingleEventInput(
                            summary="Sync",
                            start_datetime="2026-01-15T10:00:00",
                            calendar_id="cal-1",
                            location="Room 3",
                            attendees=["a@b.com"],
                            create_meeting_room=True,
                        )
                    ],
                ),
                metadata=({"cal-1": "#abcdef"}, {"cal-1": "Team"}),
            )
        # Pin the whole created event so a wrong key, default, or dropped field is caught.
        assert out["created_events"][0] == {
            "index": 0,
            "summary": "Sync",
            "event_id": "evt-1",
            "calendar_id": "cal-1",
            "link": "https://cal/evt-1",
            "start": {"dateTime": "2026-01-15T10:00:00+05:30"},
            "end": {"dateTime": "2026-01-15T10:30:00+05:30"},
        }
        streamed = writer.call_args[0][0]["calendar_fetch_data"][0]
        assert streamed["calendar_name"] == "Team"
        assert streamed["background_color"] == "#abcdef"

    def test_metadata_failure_still_creates_with_defaults(self, tools, writer) -> None:
        with (
            patch(
                f"{MODULE}.get_config",
                return_value={"configurable": {"user_timezone": "+05:30"}},
            ),
            patch(f"{MODULE}.log") as logged,
        ):
            out, _ = self._run(
                tools,
                CreateEventInput(
                    events=[SingleEventInput(summary="Sync", start_datetime="2026-01-15T10:00:00")],
                ),
                raises_metadata=True,
            )
        assert out["created"] is True
        assert out["created_events"][0]["event_id"] == "evt-1"
        _assert_metadata_failure_logged(logged, "RuntimeError", "down")

    # -- validation --------------------------------------------------------

    def test_every_event_invalid_raises(self, tools, writer) -> None:
        with pytest.raises(ValueError, match="All events failed validation"):
            self._run(
                tools,
                CreateEventInput(
                    events=[SingleEventInput(summary="Bad", start_datetime="next tuesday")],
                ),
            )

    def test_partial_validation_failure_reports_the_rejected_events(self, tools, writer) -> None:
        # BUG: `errors` was discarded whenever at least one event survived, so a
        # batch where 1 of 2 events had an unparseable start time was reported to
        # the user as a clean success.
        with patch(
            f"{MODULE}.get_config",
            return_value={"configurable": {"user_timezone": "+05:30"}},
        ):
            out, _ = self._run(
                tools,
                CreateEventInput(
                    events=[
                        SingleEventInput(summary="Good", start_datetime="2026-01-15T10:00:00"),
                        SingleEventInput(summary="Bad", start_datetime="next tuesday"),
                    ],
                ),
            )
        assert len(out["created_events"]) == 1
        assert out["created_events"][0]["summary"] == "Good"
        assert len(out["errors"]) == 1
        assert out["errors"][0]["index"] == 1
        assert out["errors"][0]["summary"] == "Bad"
        assert "Invalid start_datetime" in out["errors"][0]["error"]

    def test_partial_failure_is_reported_on_the_immediate_path_too(self, tools, writer) -> None:
        with patch(
            f"{MODULE}.get_config",
            return_value={"configurable": {"user_timezone": "+05:30"}},
        ):
            out, _ = self._run(
                tools,
                CreateEventInput(
                    events=[
                        SingleEventInput(summary="Good", start_datetime="2026-01-15T10:00:00"),
                        SingleEventInput(summary="Bad", start_datetime="whenever"),
                    ],
                ),
            )
        assert out["created"] is True
        assert [e["summary"] for e in out["errors"]] == ["Bad"]

    def test_no_events_is_not_reported_as_created(self, tools, writer) -> None:
        out, _ = self._run(tools, CreateEventInput(events=[]))
        assert out["created"] is False
        assert out["errors"] == []

    # -- outside a graph run -------------------------------------------------

    def test_returns_result_without_stream_runtime(self, tools) -> None:
        # BUG: ticket redeem invokes the tool outside any graph run (bare config, no
        # Pregel runtime), so the unconditional get_stream_writer() raised KeyError
        # AFTER the Google POST and every retry duplicated the event. No writer fixture.

        token = var_child_runnable_config.set(
            {"configurable": {"user_id": "user-42", "user_timezone": "+05:30"}}
        )
        try:
            out, proxy = self._run(
                tools,
                CreateEventInput(
                    events=[SingleEventInput(summary="Call", start_datetime="2026-01-15T10:00:00")],
                ),
            )
        finally:
            var_child_runnable_config.reset(token)
        assert proxy.call_count == 1
        assert out["created"] is True
        assert out["created_events"][0]["event_id"] == "evt-1"


# ---------------------------------------------------------------------------
# CUSTOM_GATHER_CONTEXT
# ---------------------------------------------------------------------------


class TestGatherContext:
    def test_delegates_to_the_day_summary_tool(self, tools) -> None:
        # BUG: this passed date.today() — the *server's* date — which defeated the
        # per-user timezone resolution inside CUSTOM_GET_DAY_SUMMARY. Omitting it
        # lets the day summary resolve "today" in the user's own zone.
        with patch(f"{MODULE}.execute_tool", return_value={"busy_hours": 3.0}) as execute:
            out = tools["CUSTOM_GATHER_CONTEXT"](GatherContextInput(), EXECUTE_REQUEST, AUTH)
        assert out == {"busy_hours": 3.0}
        assert execute.call_args.args == ("GOOGLECALENDAR_CUSTOM_GET_DAY_SUMMARY", {}, "user-42")

    def test_missing_user_id_fails_before_dispatch(self, tools) -> None:
        with patch(f"{MODULE}.execute_tool") as execute:
            with pytest.raises(ValueError, match="Missing user_id"):
                tools["CUSTOM_GATHER_CONTEXT"](GatherContextInput(), EXECUTE_REQUEST, {})
        execute.assert_not_called()

    def test_downstream_failures_propagate(self, tools) -> None:
        with patch(f"{MODULE}.execute_tool", side_effect=RuntimeError("composio down")):
            with pytest.raises(RuntimeError, match="composio down"):
                tools["CUSTOM_GATHER_CONTEXT"](GatherContextInput(), EXECUTE_REQUEST, AUTH)


# ---------------------------------------------------------------------------
# GetDaySummaryInput default
# ---------------------------------------------------------------------------


def test_day_summary_input_leaves_today_to_the_tool() -> None:
    # BUG (root): a default_factory of datetime.now() froze "today" in the
    # server's local zone at validation time, so the tool could no longer tell
    # "the model omitted a date" from "the model asked for this date".
    assert GetDaySummaryInput().date is None
    assert GetDaySummaryInput(date="2026-03-15").date == "2026-03-15"


def test_zoneinfo_offset_guard_is_still_needed() -> None:
    # Pins the reason CUSTOM_GET_DAY_SUMMARY must go through Timezone.parse.
    with pytest.raises(Exception):
        ZoneInfo("+05:30")


def test_the_next_event_is_never_read_off_a_list_that_does_not_match() -> None:
    with pytest.raises(ValueError, match="zip"):
        _next_attended([_event({"id": "e1"})], [], datetime.now(UTC))
