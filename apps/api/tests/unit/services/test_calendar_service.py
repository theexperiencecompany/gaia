"""Unit tests for the calendar service (app/services/calendar_service.py).

Every Google Calendar API call routes through the async Composio
proxy_request; preferences go through calendar_repository. Tests mock
those two seams and assert the shape of each request. Pure helpers
(filter_events/format_event_for_frontend) stay synchronous.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, tzinfo
from typing import Any, ClassVar, Self
from unittest.mock import AsyncMock, Mock, call, patch

from fastapi import HTTPException
import pytest

from app.constants.calendar import CALENDAR_CHANGED_EVENT
from app.models.calendar_models import (
    CalendarEventDisplay,
    CalendarPreferencesDocument,
    CalendarPreferencesResponse,
    CalendarPreferencesUpdateResponse,
    EventCreateRequest,
    EventDeleteRequest,
    EventDeleteResponse,
    EventUpdateRequest,
    GoogleCalendarEventDateTime,
    GoogleCalendarEventResource,
    GoogleCalendarEventsPage,
    RecurrenceData,
    RecurrenceRule,
)
from app.services.calendar_service import (
    _all_day_bounds,
    create_calendar_event,
    delete_calendar_event,
    fetch_calendar_events,
    filter_events,
    format_event_for_frontend,
    get_calendar_events,
    get_calendar_events_by_id,
    get_calendar_metadata_map,
    get_user_calendar_preferences,
    list_calendars,
    read_calendar_event,
    search_calendar_events_native,
    search_events_in_calendar,
    to_calendar_summaries,
    update_calendar_event,
    update_user_calendar_preferences,
)
from app.services.integrations.integration_accounts import toolkit_not_connected
from app.utils.errors import AppError, IntegrationNotConnectedError
from tests.helpers import last_await, unchecked

USER_ID = "user_test_123"
PROXY_PATH = "app.services.calendar_service.proxy_request"


@pytest.fixture
def announced() -> Iterator[AsyncMock]:
    """Record the socket announce a write to Google makes to the user's open clients."""
    with patch("app.services.calendar_service.websocket_manager.announce", AsyncMock()) as announce:
        yield announce


@pytest.fixture
def mock_proxy(announced: AsyncMock) -> Iterator[AsyncMock]:
    with patch(PROXY_PATH, new_callable=AsyncMock) as proxy:
        proxy.return_value = {}
        yield proxy


@pytest.fixture
def mock_calendar_repo() -> Iterator[AsyncMock]:
    with patch("app.services.calendar_service.calendar_repository", new_callable=AsyncMock) as repo:
        repo.get_for_user.return_value = None
        repo.set_selected_calendars.return_value = True
        yield repo


def _prefs(selected: list[str]) -> CalendarPreferencesDocument:
    return CalendarPreferencesDocument(user_id=USER_ID, selected_calendars=selected)


def _http_error(status: int, body: dict[str, Any] | None = None) -> AppError:
    return AppError(
        message=f"GOOGLECALENDAR API error ({status})",
        status_code=status,
        meta={"provider_response": body or {}},
    )


TEAMMATE_PRIMARY_ID = "teammate@example.com"
TEAM_CALENDAR_ID = "c_team@group.calendar.google.com"
# Google's calendarList reports the primary calendar under its real id, never the alias.
TEAMMATE_CALENDAR_LIST = {
    "items": [
        {"id": TEAM_CALENDAR_ID, "summary": "Team"},
        {"id": TEAMMATE_PRIMARY_ID, "summary": TEAMMATE_PRIMARY_ID, "primary": True},
    ]
}


@pytest.fixture
def mock_fetch_events() -> Iterator[AsyncMock]:
    with patch(
        "app.services.calendar_service.fetch_calendar_events", new_callable=AsyncMock
    ) as fetch:
        fetch.return_value = GoogleCalendarEventsPage()
        yield fetch


def _requested_calendar_ids(call_mock: AsyncMock) -> list[str]:
    return [call.args[0] for call in call_mock.await_args_list]


class TestCalendarSelectionResolution:
    @pytest.mark.regression
    async def test_stored_primary_alias_reads_the_primary_calendar_and_is_rewritten(
        self, mock_proxy, mock_calendar_repo, mock_fetch_events
    ):
        """Regression: a stored "primary" matched no listed id, so every read returned zero events."""
        mock_proxy.return_value = TEAMMATE_CALENDAR_LIST
        mock_calendar_repo.get_for_user.return_value = _prefs(["primary"])

        result = await get_calendar_events(USER_ID)

        assert _requested_calendar_ids(mock_fetch_events) == [TEAMMATE_PRIMARY_ID]
        assert result.selected_calendars == [TEAMMATE_PRIMARY_ID]
        mock_calendar_repo.repair_selected_calendars.assert_awaited_once_with(
            USER_ID, ["primary"], [TEAMMATE_PRIMARY_ID]
        )

    async def test_stored_ids_google_no_longer_lists_are_dropped(
        self, mock_proxy, mock_calendar_repo, mock_fetch_events
    ):
        mock_proxy.return_value = TEAMMATE_CALENDAR_LIST
        mock_calendar_repo.get_for_user.return_value = _prefs([TEAM_CALENDAR_ID, "deleted-cal"])

        await get_calendar_events(USER_ID)

        assert _requested_calendar_ids(mock_fetch_events) == [TEAM_CALENDAR_ID]
        mock_calendar_repo.repair_selected_calendars.assert_awaited_once_with(
            USER_ID, [TEAM_CALENDAR_ID, "deleted-cal"], [TEAM_CALENDAR_ID]
        )

    async def test_stored_selection_matching_nothing_warns_and_reads_every_calendar(
        self, mock_proxy, mock_calendar_repo, mock_fetch_events
    ):
        mock_proxy.return_value = TEAMMATE_CALENDAR_LIST
        mock_calendar_repo.get_for_user.return_value = _prefs(["deleted-cal"])

        with patch("app.services.calendar_service.log") as mock_log:
            await get_calendar_events(USER_ID)

        assert _requested_calendar_ids(mock_fetch_events) == [
            TEAM_CALENDAR_ID,
            TEAMMATE_PRIMARY_ID,
        ]
        mock_log.warning.assert_called_once_with(
            "Calendar selection names no listed calendar, reading every calendar",
            user_id=USER_ID,
            stale_calendar_ids=["deleted-cal"],
        )

    async def test_no_stored_selection_reads_every_calendar_without_warning(
        self, mock_proxy, mock_calendar_repo, mock_fetch_events
    ):
        mock_proxy.return_value = TEAMMATE_CALENDAR_LIST

        with patch("app.services.calendar_service.log") as mock_log:
            await get_calendar_events(USER_ID)

        assert _requested_calendar_ids(mock_fetch_events) == [
            TEAM_CALENDAR_ID,
            TEAMMATE_PRIMARY_ID,
        ]
        mock_log.warning.assert_not_called()
        mock_calendar_repo.repair_selected_calendars.assert_awaited_once_with(
            USER_ID, None, [TEAM_CALENDAR_ID, TEAMMATE_PRIMARY_ID]
        )

    async def test_an_empty_calendar_list_never_rewrites_the_stored_selection(
        self, mock_proxy, mock_calendar_repo, mock_fetch_events
    ):
        mock_proxy.return_value = {"items": []}
        mock_calendar_repo.get_for_user.return_value = _prefs([TEAM_CALENDAR_ID])

        await get_calendar_events(USER_ID)

        mock_calendar_repo.repair_selected_calendars.assert_not_awaited()

    async def test_a_valid_stored_selection_is_not_rewritten(
        self, mock_proxy, mock_calendar_repo, mock_fetch_events
    ):
        mock_proxy.return_value = TEAMMATE_CALENDAR_LIST
        mock_calendar_repo.get_for_user.return_value = _prefs([TEAMMATE_PRIMARY_ID])

        await get_calendar_events(USER_ID)

        mock_calendar_repo.repair_selected_calendars.assert_not_awaited()

    async def test_an_explicit_selection_filters_one_read_without_overwriting_the_preference(
        self, mock_proxy, mock_calendar_repo, mock_fetch_events
    ):
        """Regression: the agent's calendar_ids=["primary"] was persisted as the user's selection."""
        mock_proxy.return_value = TEAMMATE_CALENDAR_LIST
        mock_calendar_repo.get_for_user.return_value = _prefs([TEAM_CALENDAR_ID])

        with patch("app.services.calendar_service.log") as mock_log:
            result = await get_calendar_events(USER_ID, selected_calendars=["primary"])

        mock_log.warning.assert_not_called()
        assert _requested_calendar_ids(mock_fetch_events) == [TEAMMATE_PRIMARY_ID]
        assert result.selected_calendars == [TEAMMATE_PRIMARY_ID]
        mock_calendar_repo.set_selected_calendars.assert_not_awaited()
        mock_calendar_repo.repair_selected_calendars.assert_not_awaited()

    async def test_an_explicit_selection_naming_no_listed_calendar_reads_nothing(
        self, mock_proxy, mock_calendar_repo, mock_fetch_events
    ):
        mock_proxy.return_value = TEAMMATE_CALENDAR_LIST
        mock_calendar_repo.get_for_user.return_value = _prefs([TEAM_CALENDAR_ID])

        with patch("app.services.calendar_service.log") as mock_log:
            result = await get_calendar_events(USER_ID, selected_calendars=["removed-calendar"])

        mock_fetch_events.assert_not_awaited()
        assert result.events == []
        assert result.selected_calendars == []
        mock_log.warning.assert_called_once_with(
            "Calendar filter names no listed calendar",
            user_id=USER_ID,
            stale_calendar_ids=["removed-calendar"],
        )

    async def test_an_explicit_empty_selection_reads_nothing(
        self, mock_proxy, mock_calendar_repo, mock_fetch_events
    ):
        mock_proxy.return_value = TEAMMATE_CALENDAR_LIST
        mock_calendar_repo.get_for_user.return_value = _prefs([TEAM_CALENDAR_ID])

        result = await get_calendar_events(USER_ID, selected_calendars=[])

        mock_fetch_events.assert_not_awaited()
        assert result.selected_calendars == []
        mock_calendar_repo.get_for_user.assert_not_awaited()

    @pytest.mark.regression
    async def test_search_resolves_the_stored_primary_alias(self, mock_proxy, mock_calendar_repo):
        mock_proxy.return_value = TEAMMATE_CALENDAR_LIST
        mock_calendar_repo.get_for_user.return_value = _prefs(["primary"])
        with patch(
            "app.services.calendar_service.search_events_in_calendar", new_callable=AsyncMock
        ) as mock_search:
            mock_search.return_value = GoogleCalendarEventsPage(
                items=[
                    GoogleCalendarEventResource(
                        id="e1", start=GoogleCalendarEventDateTime(dateTime="2025-01-01T10:00")
                    )
                ]
            )
            await search_calendar_events_native("standup", USER_ID)

        assert _requested_calendar_ids(mock_search) == [TEAMMATE_PRIMARY_ID]

    async def test_saving_preferences_stores_real_calendar_ids(
        self, mock_proxy, mock_calendar_repo
    ):
        mock_proxy.return_value = TEAMMATE_CALENDAR_LIST

        with patch("app.services.calendar_service.log") as mock_log:
            await update_user_calendar_preferences(
                USER_ID, ["primary", "deleted-cal", TEAM_CALENDAR_ID]
            )

        assert last_await(mock_proxy).args[0].user_id == USER_ID
        mock_calendar_repo.set_selected_calendars.assert_awaited_once_with(
            USER_ID, [TEAM_CALENDAR_ID, TEAMMATE_PRIMARY_ID]
        )
        mock_log.warning.assert_called_once_with(
            "Dropping calendar ids the user's calendar list does not contain",
            user_id=USER_ID,
            stale_calendar_ids=["deleted-cal"],
        )


# ---------------------------------------------------------------------------
# Pure helpers (synchronous)
# ---------------------------------------------------------------------------


class TestFilterEvents:
    def test_drops_birthdays(self):
        events = [
            GoogleCalendarEventResource(
                id="b", eventType="birthday", start=GoogleCalendarEventDateTime(date="2025-01-01")
            ),
            GoogleCalendarEventResource(
                id="d", eventType="default", start=GoogleCalendarEventDateTime(date="2025-01-02")
            ),
        ]
        kept = filter_events(events)
        assert [event.id for event in kept] == ["d"]
        assert kept[0].start is not None
        assert kept[0].start.date == "2025-01-02"

    def test_drops_events_without_start(self):
        events = [
            GoogleCalendarEventResource(id="no-start", eventType="default"),
            GoogleCalendarEventResource(
                id="empty-start", eventType="default", start=GoogleCalendarEventDateTime()
            ),
            GoogleCalendarEventResource(
                id="timed",
                eventType="default",
                start=GoogleCalendarEventDateTime(dateTime="2025-01-01T10:00"),
            ),
        ]
        assert [event.id for event in filter_events(events)] == ["timed"]


class TestFormatEventForFrontend:
    def test_uses_metadata_maps(self):
        event = GoogleCalendarEventResource(
            summary="Lunch",
            start=GoogleCalendarEventDateTime(dateTime="2025-01-15T12:00"),
            end=GoogleCalendarEventDateTime(dateTime="2025-01-15T13:00"),
            calendarId="cal-1",
        )
        formatted = format_event_for_frontend(event, {"cal-1": "#abc"}, {"cal-1": "Work"})
        assert formatted == CalendarEventDisplay(
            summary="Lunch",
            start_time="2025-01-15T12:00",
            end_time="2025-01-15T13:00",
            calendar_name="Work",
            background_color="#abc",
        )


# ---------------------------------------------------------------------------
# list_calendars / metadata
# ---------------------------------------------------------------------------


class TestListCalendars:
    async def test_returns_full_data(self, mock_proxy):
        items = [{"id": "cal-1", "summary": "Work", "description": "d", "backgroundColor": "#abc"}]
        mock_proxy.return_value = {"items": items}
        result = await list_calendars(USER_ID)
        assert [entry.id for entry in result.items] == ["cal-1"]
        assert result.items[0].summary == "Work"
        # Google's extra keys ride through untouched for the web client.
        assert result.items[0].model_dump() == items[0]
        request = mock_proxy.call_args.args[0]
        assert request.toolkit == "GOOGLECALENDAR"
        assert request.endpoint.endswith("/users/me/calendarList")
        assert request.method == "GET"
        assert request.user_id == USER_ID

    async def test_a_read_announces_nothing(self, mock_proxy, announced):
        mock_proxy.return_value = {"items": []}
        await list_calendars(USER_ID)
        announced.assert_not_awaited()

    async def test_short_format_returns_subset(self, mock_proxy):
        mock_proxy.return_value = {
            "items": [
                {
                    "id": "c1",
                    "summary": "A",
                    "description": "x",
                    "backgroundColor": "#1",
                    "etag": "drop-me",
                }
            ]
        }
        result = to_calendar_summaries(await list_calendars(USER_ID))
        assert [summary.model_dump() for summary in result] == [
            {"id": "c1", "summary": "A", "description": "x", "backgroundColor": "#1"}
        ]

    async def test_propagates_proxy_error_as_http_exception(self, mock_proxy):
        mock_proxy.side_effect = _http_error(500, {"error": {"message": "boom"}})
        with pytest.raises(HTTPException) as exc:
            await list_calendars(USER_ID)
        assert exc.value.status_code == 500
        assert "boom" in str(exc.value.detail)

    @pytest.mark.parametrize(
        "body",
        [{}, {"error": "invalid_grant"}, {"error": {"code": 500}}],
        ids=["empty", "oauth_string_error", "no_message"],
    )
    async def test_a_body_without_a_google_message_keeps_the_proxy_message(self, mock_proxy, body):
        mock_proxy.side_effect = _http_error(502, body)
        with pytest.raises(HTTPException) as exc:
            await list_calendars(USER_ID)
        assert exc.value.detail == "GOOGLECALENDAR API error (502)"

    async def test_a_disconnected_integration_forwards_the_one_typed_error(self, mock_proxy):
        """The app's AppError handler renders it; a hand-built detail here was a second copy."""
        not_connected = toolkit_not_connected("GOOGLECALENDAR", "no account")
        mock_proxy.side_effect = not_connected
        with pytest.raises(IntegrationNotConnectedError) as exc:
            await list_calendars(USER_ID)
        assert exc.value is not_connected


class TestGetCalendarMetadataMap:
    async def test_returns_color_and_name_maps(self, mock_proxy):
        mock_proxy.return_value = {
            "items": [
                {"id": "c1", "summary": "Work", "backgroundColor": "#fff"},
                {"id": "c2", "summary": "Home", "backgroundColor": "#00bbff"},
            ]
        }
        color_map, name_map = await get_calendar_metadata_map(USER_ID)
        assert color_map == {"c1": "#fff", "c2": "#00bbff"}
        assert name_map == {"c1": "Work", "c2": "Home"}


# ---------------------------------------------------------------------------
# fetch_calendar_events / search
# ---------------------------------------------------------------------------


class TestFetchCalendarEvents:
    async def test_passes_query_params(self, mock_proxy):
        mock_proxy.return_value = {"items": []}
        await fetch_calendar_events(
            "primary",
            USER_ID,
            page_token="tk",
            time_min="2025-01-01T00:00:00Z",
            time_max="2025-01-02T00:00:00Z",
            max_results=42,
        )
        request = mock_proxy.call_args.args[0]
        assert request.endpoint.endswith("/calendars/primary/events")
        assert request.method == "GET"
        assert request.query["maxResults"] == 42
        assert request.query["pageToken"] == "tk"
        assert request.query["timeMin"] == "2025-01-01T00:00:00Z"
        assert request.query["timeMax"] == "2025-01-02T00:00:00Z"
        assert request.query["singleEvents"] == "true"


class TestSearchEventsInCalendar:
    async def test_search_query_in_params(self, mock_proxy):
        mock_proxy.return_value = {"items": []}
        await search_events_in_calendar("primary", "lunch", USER_ID)
        request = mock_proxy.call_args.args[0]
        assert request.query["q"] == "lunch"
        assert request.query["maxResults"] == 50

    async def test_propagates_error(self, mock_proxy):
        mock_proxy.side_effect = _http_error(500)
        with pytest.raises(HTTPException):
            await search_events_in_calendar("primary", "lunch", USER_ID)


# ---------------------------------------------------------------------------
# create / update / delete
# ---------------------------------------------------------------------------


class _UTCOnlyDateTime(datetime):
    """datetime stand-in whose local-time read lands on the previous day, exposing a non-UTC clock."""

    @classmethod
    def now(cls, tz: tzinfo | None = None) -> Self:
        if tz is None:
            return cls(2026, 6, 14, 20, 0)  # naive local read: previous day
        return cls(2026, 6, 15, 2, 0, tzinfo=UTC)


class TestAllDayBounds:
    """Defaulting rules: explicit bounds pass through, a missing end is next day, missing start is UTC today."""

    def test_a_start_with_no_end_ends_the_next_day(self) -> None:
        # The Pydantic model requires both fields; the service still defends the
        # partial shapes, so mutate after construction like the timed-event test.
        event = EventCreateRequest(
            summary="Trip", description="", start="2026-06-15", end="2026-06-20"
        )
        event.end = ""

        start, end = _all_day_bounds(event)

        assert start == GoogleCalendarEventDateTime(date="2026-06-15")
        assert end == GoogleCalendarEventDateTime(date="2026-06-16")

    @patch("app.services.calendar_service.datetime", _UTCOnlyDateTime)
    def test_a_missing_start_defaults_to_today_on_the_utc_calendar(self) -> None:
        """The default must follow the UTC calendar; the fake clock's local read is the previous day."""
        event = EventCreateRequest(
            summary="Today",
            description="",
            start="2026-06-15",
            end="2026-06-16",
        )
        event.start = None
        event.end = None

        start, end = _all_day_bounds(event)

        assert start == GoogleCalendarEventDateTime(date="2026-06-15")
        assert end == GoogleCalendarEventDateTime(date="2026-06-16")


class TestCreateCalendarEvent:
    async def test_creates_time_specific_event(self, mock_proxy):
        mock_proxy.return_value = {"id": "evt-1", "htmlLink": "x"}
        event = EventCreateRequest(
            summary="Sync",
            description="",
            start="2025-01-15T10:00:00Z",
            end="2025-01-15T11:00:00Z",
            timezone="UTC",
        )
        result = await create_calendar_event(event, USER_ID)
        assert result.id == "evt-1"
        request = mock_proxy.call_args.args[0]
        assert request.method == "POST"
        assert request.endpoint.endswith("/calendars/primary/events")
        # exclude_none: Google rejects an explicit null, so unset fields are absent.
        assert request.body == {
            "summary": "Sync",
            "description": "",
            "start": {"dateTime": "2025-01-15T10:00:00Z", "timeZone": "UTC"},
            "end": {"dateTime": "2025-01-15T11:00:00Z", "timeZone": "UTC"},
        }

    async def test_all_day_event(self, mock_proxy):
        mock_proxy.return_value = {"id": "evt"}
        event = EventCreateRequest(
            summary="Vacation",
            description="",
            is_all_day=True,
            start="2025-01-15",
            end="2025-01-16",
        )
        await create_calendar_event(event, USER_ID)
        body = mock_proxy.call_args.args[0].body
        assert body["start"] == {"date": "2025-01-15"}
        assert body["end"] == {"date": "2025-01-16"}

    @patch("app.services.calendar_service.datetime", _UTCOnlyDateTime)
    async def test_with_meeting_room_adds_conference_data(self, mock_proxy):
        mock_proxy.return_value = {"id": "evt"}
        event = EventCreateRequest(
            summary="Meet",
            description="",
            start="2025-01-15T10:00:00Z",
            end="2025-01-15T11:00:00Z",
            create_meeting_room=True,
        )
        await create_calendar_event(event, USER_ID)
        request = mock_proxy.call_args.args[0]
        assert request.body["conferenceData"]["createRequest"]["conferenceSolutionKey"] == {
            "type": "hangoutsMeet"
        }
        assert request.query["conferenceDataVersion"] == "1"
        # The request id is a uniqueness token minted from the UTC clock — the
        # fake clock pins it exactly (a local-time read lands 6h+ off).
        assert (
            request.body["conferenceData"]["createRequest"]["requestId"]
            == f"meet_{int(datetime(2026, 6, 15, 2, 0, tzinfo=UTC).timestamp())}"
        )

    async def test_missing_start_for_timed_event_raises(self, mock_proxy):
        event = EventCreateRequest(
            summary="x",
            description="",
            is_all_day=False,
            start="2025-01-15T10:00:00Z",
            end="2025-01-15T11:00:00Z",
        )
        # The Pydantic model rejects empty strings, so mutate after construction.
        event.start = None
        event.end = None
        with pytest.raises(HTTPException) as exc:
            await create_calendar_event(event, USER_ID)
        assert exc.value.status_code == 400

    @pytest.mark.parametrize("missing", ["start", "end"])
    async def test_missing_single_bound_for_timed_event_raises(self, mock_proxy, missing):
        """Both bounds are required individually, or a half-bounded timed event would reach Google."""
        event = EventCreateRequest(
            summary="x",
            description="",
            is_all_day=False,
            start="2025-01-15T10:00:00Z",
            end="2025-01-15T11:00:00Z",
        )
        setattr(event, missing, None)
        with pytest.raises(HTTPException) as exc:
            await create_calendar_event(event, USER_ID)
        assert exc.value.status_code == 400
        assert exc.value.detail == "Start and end times are required for time-specific events"
        mock_proxy.assert_not_awaited()

    async def test_invalid_timezone_for_timed_event_raises(self, mock_proxy):
        """A timezone that fails GoogleCalendarEventDateTime validation surfaces as a 400 error."""
        event = EventCreateRequest(
            summary="x",
            description="",
            is_all_day=False,
            start="2025-01-15T10:00:00Z",
            end="2025-01-15T11:00:00Z",
        )
        unchecked(event).timezone = 123  # type-invalid value; set post-construction like above
        with pytest.raises(HTTPException) as exc:
            await create_calendar_event(event, USER_ID)
        assert exc.value.status_code == 400
        assert str(exc.value.detail).startswith("Invalid datetime format:")
        mock_proxy.assert_not_awaited()

    async def test_failing_recurrence_conversion_raises_400(self, mock_proxy):
        event = EventCreateRequest(
            summary="x",
            description="",
            is_all_day=False,
            start="2025-01-15T10:00:00Z",
            end="2025-01-15T11:00:00Z",
            recurrence=RecurrenceData(rrule=RecurrenceRule(frequency="DAILY")),
        )
        recurrence = Mock(spec=["to_google_calendar_format"])
        recurrence.to_google_calendar_format.side_effect = ValueError("boom")
        event.recurrence = recurrence
        with pytest.raises(HTTPException) as exc:
            await create_calendar_event(event, USER_ID)
        assert exc.value.status_code == 400
        assert exc.value.detail == "Invalid recurrence rule format: boom"
        mock_proxy.assert_not_awaited()


class TestDeleteCalendarEvent:
    async def test_deletes_event(self, mock_proxy):
        mock_proxy.return_value = None
        result = await delete_calendar_event(
            EventDeleteRequest(event_id="evt-1", calendar_id="primary"), USER_ID
        )
        assert result == EventDeleteResponse(success=True, message="Event deleted successfully")
        request = mock_proxy.call_args.args[0]
        assert request.method == "DELETE"
        assert request.endpoint.endswith("/calendars/primary/events/evt-1")

    async def test_a_delete_tells_the_users_open_clients_to_re_read(self, mock_proxy, announced):
        mock_proxy.return_value = None
        await delete_calendar_event(
            EventDeleteRequest(event_id="evt-1", calendar_id="primary"), USER_ID
        )
        announced.assert_awaited_once_with(USER_ID, {"type": CALENDAR_CHANGED_EVENT})

    async def test_404_raises_clean_message(self, mock_proxy):
        mock_proxy.side_effect = _http_error(404)
        with pytest.raises(HTTPException) as exc:
            await delete_calendar_event(
                EventDeleteRequest(event_id="x", calendar_id="primary"), USER_ID
            )
        assert exc.value.status_code == 404
        assert exc.value.detail == "Event not found or already deleted"

    async def test_percent_encodes_calendar_id_with_reserved_chars(self, mock_proxy):
        """Calendar IDs contain '@'/'#'; unencoded, those break the URL path (404s or a truncated path)."""
        mock_proxy.return_value = None
        await delete_calendar_event(
            EventDeleteRequest(
                event_id="evt-1", calendar_id="#contacts@group.v.calendar.google.com"
            ),
            USER_ID,
        )
        endpoint = mock_proxy.call_args.args[0].endpoint
        assert "#contacts@group.v.calendar.google.com" not in endpoint
        assert endpoint.endswith(
            "/calendars/%23contacts%40group.v.calendar.google.com/events/evt-1"
        )


class TestUpdateCalendarEvent:
    async def test_updates_summary(self, mock_proxy):
        mock_proxy.side_effect = [
            {"summary": "Old", "description": "d", "start": {}, "end": {}},
            {"id": "evt", "summary": "New"},
        ]
        result = await update_calendar_event(
            EventUpdateRequest(event_id="evt", calendar_id="primary", summary="New"),
            USER_ID,
        )
        assert result.calendarId == "primary"
        read, write = (call.args[0] for call in mock_proxy.call_args_list)
        assert read.method == "GET"
        # A PUT would clear the guests, location and meeting link this request does not name.
        assert (write.method, write.body) == ("PATCH", {"summary": "New"})
        assert (write.user_id, write.endpoint) == (USER_ID, read.endpoint)

    @pytest.mark.regression
    @pytest.mark.parametrize(
        ("stored", "request_fields", "start", "end"),
        [
            (
                {
                    "start": {"dateTime": "2026-01-10T09:00:00Z", "timeZone": "Europe/Paris"},
                    "end": {"dateTime": "2026-01-10T10:00:00Z", "timeZone": "Europe/Paris"},
                },
                {"end": "2026-01-10T11:00:00Z"},
                {"dateTime": "2026-01-10T09:00:00Z", "timeZone": "Europe/Paris"},
                {"dateTime": "2026-01-10T11:00:00Z", "timeZone": "Europe/Paris"},
            ),
            (
                {
                    "start": {"dateTime": "2026-01-10T09:00:00Z"},
                    "end": {"dateTime": "2026-01-10T10:00:00Z"},
                },
                {"start": "2026-01-10T08:00:00Z"},
                {"dateTime": "2026-01-10T08:00:00Z"},
                {"dateTime": "2026-01-10T10:00:00Z"},
            ),
            (
                {
                    "start": {"dateTime": "2026-01-10T09:00:00Z", "timeZone": "Europe/Paris"},
                    "end": {"dateTime": "2026-01-10T10:00:00Z"},
                },
                {"is_all_day": True, "start": "2026-01-10", "end": "2026-01-11"},
                {"date": "2026-01-10", "dateTime": None, "timeZone": None},
                {"date": "2026-01-11", "dateTime": None},
            ),
            (
                {"start": {"date": "2026-01-10"}, "end": {"date": "2026-01-11"}},
                {
                    "is_all_day": False,
                    "start": "2026-01-10T09:00:00Z",
                    "end": "2026-01-10T10:00:00Z",
                    "timezone": "Europe/Paris",
                },
                {"date": None, "dateTime": "2026-01-10T09:00:00Z", "timeZone": "Europe/Paris"},
                {"date": None, "dateTime": "2026-01-10T10:00:00Z", "timeZone": "Europe/Paris"},
            ),
        ],
        ids=["one end moved", "no zone anywhere", "timed to all-day", "all-day to timed"],
    )
    async def test_new_times_replace_the_stored_ones_whole(
        self, mock_proxy, stored, request_fields, start, end
    ):
        mock_proxy.side_effect = [stored, {"id": "evt"}]

        await update_calendar_event(EventUpdateRequest(event_id="evt", **request_fields), USER_ID)

        assert mock_proxy.call_args.args[0].body == {"start": start, "end": end}

    @pytest.mark.regression
    async def test_a_new_repeat_rule_is_sent_alone(self, mock_proxy):
        mock_proxy.side_effect = [{"summary": "Old", "recurrence": ["RRULE:OLD"]}, {"id": "evt"}]
        rule = RecurrenceData(rrule=RecurrenceRule(frequency="DAILY"))

        await update_calendar_event(
            EventUpdateRequest(event_id="evt", description="", recurrence=rule), USER_ID
        )

        assert mock_proxy.call_args.args[0].body == {
            "description": "",
            "recurrence": rule.to_google_calendar_format(),
        }

    async def test_percent_encodes_calendar_id_with_reserved_chars(self, mock_proxy):
        """Same bug as delete_calendar_event: the GET+PUT endpoint interpolates the id unencoded."""
        mock_proxy.side_effect = [
            {"summary": "Old", "description": "d", "start": {}, "end": {}},
            {"id": "evt", "summary": "New"},
        ]
        await update_calendar_event(
            EventUpdateRequest(
                event_id="evt",
                calendar_id="user@group.calendar.google.com",
                summary="New",
            ),
            USER_ID,
        )
        get_endpoint = mock_proxy.call_args_list[0].args[0].endpoint
        assert "user@group.calendar.google.com" not in get_endpoint
        assert get_endpoint.endswith("/calendars/user%40group.calendar.google.com/events/evt")

    async def test_get_404_raises_not_found_detail(self, mock_proxy):
        mock_proxy.side_effect = _http_error(404)
        with pytest.raises(HTTPException) as exc:
            await update_calendar_event(
                EventUpdateRequest(event_id="gone", calendar_id="primary", summary="New"),
                USER_ID,
            )
        assert exc.value.status_code == 404
        assert exc.value.detail == "Event not found or access denied"
        assert mock_proxy.await_count == 1

    async def test_write_404_raises_not_found_detail(self, mock_proxy):
        mock_proxy.side_effect = [
            {"summary": "Old", "description": "d", "start": {}, "end": {}},
            _http_error(404),
        ]
        with pytest.raises(HTTPException) as exc:
            await update_calendar_event(
                EventUpdateRequest(event_id="evt", calendar_id="primary", summary="New"),
                USER_ID,
            )
        assert exc.value.status_code == 404
        assert exc.value.detail == "Event not found or access denied"
        assert [call.args[0].method for call in mock_proxy.call_args_list] == ["GET", "PATCH"]

    async def test_failing_recurrence_conversion_logs_and_raises_400(self, mock_proxy):
        existing = {
            "summary": "Old",
            "description": "d",
            "start": {"dateTime": "2025-01-10T09:00:00Z"},
            "end": {"dateTime": "2025-01-10T10:00:00Z"},
        }
        mock_proxy.side_effect = [existing]
        request = EventUpdateRequest(event_id="evt", calendar_id="primary")
        recurrence = Mock(spec=["to_google_calendar_format"])
        recurrence.to_google_calendar_format.side_effect = ValueError("bad rule")
        request.recurrence = recurrence
        with (
            patch("app.services.calendar_service.log") as mock_log,
            pytest.raises(HTTPException) as exc,
        ):
            await update_calendar_event(request, USER_ID)
        assert exc.value.status_code == 400
        assert exc.value.detail == "Invalid recurrence rule format: bad rule"
        mock_log.error.assert_called_once()
        assert mock_log.error.call_args.kwargs["error_type"] == "ValueError"
        mock_proxy.assert_awaited_once()

    async def test_invalid_timezone_offset_in_update_raises_400(self, mock_proxy):
        """A bad timezone on a timed update surfaces as a 400 before any write."""
        mock_proxy.side_effect = [
            {
                "summary": "Old",
                "description": "d",
                "start": {"dateTime": "2025-01-10T09:00:00Z"},
                "end": {"dateTime": "2025-01-10T10:00:00Z"},
            },
        ]
        request = EventUpdateRequest(
            event_id="evt",
            calendar_id="primary",
            start="2025-01-15T10:00:00Z",
            end="2025-01-15T11:00:00Z",
        )
        unchecked(request).timezone_offset = 123  # type-invalid value; set post-construction
        with pytest.raises(HTTPException) as exc:
            await update_calendar_event(request, USER_ID)
        assert exc.value.status_code == 400
        assert str(exc.value.detail).startswith("Invalid datetime format:")
        assert [call.args[0].method for call in mock_proxy.call_args_list] == ["GET"]


# ---------------------------------------------------------------------------
# Higher-level orchestration
# ---------------------------------------------------------------------------


class TestGetCalendarEvents:
    async def test_uses_existing_preferences(self, mock_proxy, mock_calendar_repo):
        mock_proxy.return_value = {"items": [{"id": "c1", "summary": "Work"}]}
        mock_calendar_repo.get_for_user.return_value = _prefs(["c1"])
        with patch(
            "app.services.calendar_service.fetch_calendar_events", new_callable=AsyncMock
        ) as mock_fetch:
            mock_fetch.return_value = GoogleCalendarEventsPage()
            result = await get_calendar_events(USER_ID)
        assert result.selected_calendars == ["c1"]

    async def test_seeds_preferences_when_missing(self, mock_proxy, mock_calendar_repo):
        mock_proxy.return_value = {"items": [{"id": "c1"}, {"id": "c2"}]}
        mock_calendar_repo.get_for_user.return_value = None
        with patch(
            "app.services.calendar_service.fetch_calendar_events", new_callable=AsyncMock
        ) as mock_fetch:
            mock_fetch.return_value = GoogleCalendarEventsPage()
            await get_calendar_events(USER_ID)
        mock_calendar_repo.repair_selected_calendars.assert_awaited_once_with(
            USER_ID, None, ["c1", "c2"]
        )

    @pytest.mark.parametrize(("fetch_all", "announced"), [(True, True), (False, False)])
    async def test_only_an_unpaged_read_announces_that_it_fetches_everything(
        self, mock_proxy, mock_calendar_repo, fetch_all: bool, announced: bool
    ):
        mock_proxy.return_value = {"items": [{"id": "c1"}]}
        mock_calendar_repo.get_for_user.return_value = _prefs(["c1"])
        with (
            patch(
                "app.services.calendar_service.fetch_calendar_events", new_callable=AsyncMock
            ) as mock_page,
            patch(
                "app.services.calendar_service.fetch_all_calendar_events", new_callable=AsyncMock
            ) as mock_all,
            patch("app.services.calendar_service.log") as mock_log,
        ):
            mock_page.return_value = GoogleCalendarEventsPage()
            mock_all.return_value.items = []
            mock_all.return_value.truncated = False
            await get_calendar_events(USER_ID, fetch_all=fetch_all)

        messages = [logged.args[0] for logged in mock_log.info.call_args_list]
        assert ("Fetching ALL events for calendars in date range" in messages) is announced

    @pytest.mark.regression
    async def test_a_calendar_with_another_page_is_reported_as_cut_short(
        self, mock_proxy, mock_calendar_repo
    ):
        mock_proxy.return_value = {"items": [{"id": "c1"}, {"id": "c2"}]}
        mock_calendar_repo.get_for_user.return_value = _prefs(["c1", "c2"])
        event = {"id": "e1", "start": {"date": "2026-01-10"}}
        pages = [
            GoogleCalendarEventsPage.model_validate({"items": [event], "nextPageToken": "more"}),
            GoogleCalendarEventsPage(),
        ]
        fetch = AsyncMock(side_effect=pages)
        with patch("app.services.calendar_service.fetch_calendar_events", fetch):
            result = await get_calendar_events(
                USER_ID, time_min="from", time_max="until", max_results=1
            )

        assert [found.id for found in result.events] == ["e1"]
        assert result.has_more
        assert result.calendars_truncated == ["c1"]
        assert fetch.await_args_list == [
            call(cal_id, USER_ID, None, "from", "until", 1) for cal_id in ("c1", "c2")
        ]


class TestGetCalendarEventsById:
    async def test_returns_filtered_events(self, mock_proxy):
        mock_proxy.return_value = {
            "items": [
                {"start": {"dateTime": "2025-01-01T10:00"}, "id": "e1"},
                {"eventType": "birthday", "start": {"date": "2025-01-02"}, "id": "e2"},
            ],
            "nextPageToken": "tk",
        }
        result = await get_calendar_events_by_id("primary", USER_ID)
        assert len(result.events) == 1
        assert result.events[0].id == "e1"
        assert result.next_page_token == "tk"


class TestSearchCalendarEventsNative:
    async def test_searches_selected_calendars(self, mock_proxy, mock_calendar_repo):
        mock_calendar_repo.get_for_user.return_value = _prefs(["c1"])
        mock_proxy.return_value = {"items": [{"id": "c1", "summary": "Work"}]}
        with patch(
            "app.services.calendar_service.search_events_in_calendar", new_callable=AsyncMock
        ) as mock_search:
            mock_search.return_value = GoogleCalendarEventsPage(
                items=[
                    GoogleCalendarEventResource(
                        id="e1", start=GoogleCalendarEventDateTime(dateTime="2025-01-01T10:00")
                    )
                ]
            )
            result = await search_calendar_events_native("foo", USER_ID)
        assert result.total_matches == 1


# ---------------------------------------------------------------------------
# Preferences (repository-backed)
# ---------------------------------------------------------------------------


class TestPreferences:
    async def test_get_returns_selected_calendars(self, mock_calendar_repo):
        mock_calendar_repo.get_for_user.return_value = _prefs(["c1"])
        assert await get_user_calendar_preferences(USER_ID) == CalendarPreferencesResponse(
            selected_calendars=["c1"]
        )

    async def test_get_raises_when_missing(self, mock_calendar_repo):
        mock_calendar_repo.get_for_user.return_value = None
        with pytest.raises(HTTPException) as exc:
            await get_user_calendar_preferences(USER_ID)
        assert exc.value.status_code == 404

    async def test_update_returns_success_message(self, mock_proxy, mock_calendar_repo):
        mock_proxy.return_value = {"items": [{"id": "c1"}]}
        mock_calendar_repo.set_selected_calendars.return_value = True
        assert await update_user_calendar_preferences(
            USER_ID, ["c1"]
        ) == CalendarPreferencesUpdateResponse(message="Calendar preferences updated successfully")

    async def test_update_no_change_message(self, mock_proxy, mock_calendar_repo):
        mock_proxy.return_value = {"items": [{"id": "c1"}]}
        mock_calendar_repo.set_selected_calendars.return_value = False
        assert await update_user_calendar_preferences(
            USER_ID, ["c1"]
        ) == CalendarPreferencesUpdateResponse(message="No changes made to calendar preferences")


# ---------------------------------------------------------------------------
# Exact-behavior pins for the native search + delete paths
# ---------------------------------------------------------------------------


class TestSearchCalendarEventsNativePins:
    async def test_result_fields_are_exact(self, mock_proxy, mock_calendar_repo):
        mock_calendar_repo.get_for_user.return_value = _prefs(["c1"])
        mock_proxy.return_value = {"items": [{"id": "c1", "summary": "Work"}]}
        with patch(
            "app.services.calendar_service.search_events_in_calendar", new_callable=AsyncMock
        ) as mock_search:
            mock_search.return_value = GoogleCalendarEventsPage(items=[])
            result = await search_calendar_events_native(
                "foo", USER_ID, time_min="2025-01-01", time_max="2025-02-01"
            )
        assert result.query == "foo"
        assert result.matching_events == []
        assert result.total_matches == 0
        assert result.total_events_searched == 0
        assert result.searched_calendars == ["Work"]
        # time bounds are forwarded to every per-calendar search
        search_kwargs = last_await(mock_search).kwargs
        assert search_kwargs["time_min"] == "2025-01-01"
        assert search_kwargs["time_max"] == "2025-02-01"

    async def test_empty_selected_search_falls_back_to_all_calendars(
        self, mock_proxy, mock_calendar_repo
    ):
        # Preferences select c1, but c1 yields nothing → all calendars searched.
        mock_calendar_repo.get_for_user.return_value = _prefs(["c1"])
        mock_proxy.return_value = {
            "items": [
                {"id": "c1", "summary": "Work"},
                {"id": "c2", "summary": "Home"},
            ]
        }
        with patch(
            "app.services.calendar_service.search_events_in_calendar", new_callable=AsyncMock
        ) as mock_search:
            mock_search.return_value = GoogleCalendarEventsPage(items=[])
            result = await search_calendar_events_native("foo", USER_ID)

        searched_ids = [call.args[0] for call in mock_search.await_args_list]
        assert searched_ids == ["c1", "c2"]  # fallback covered c2 too
        assert result.searched_calendars == ["Work"]

    async def test_hits_are_tagged_with_their_source_calendar(self, mock_proxy, mock_calendar_repo):
        mock_calendar_repo.get_for_user.return_value = _prefs(["c1"])
        mock_proxy.return_value = {"items": [{"id": "c1", "summary": "Work"}]}
        event = GoogleCalendarEventResource(
            id="e1", start=GoogleCalendarEventDateTime(dateTime="2025-01-01T10:00")
        )
        with patch(
            "app.services.calendar_service.search_events_in_calendar", new_callable=AsyncMock
        ) as mock_search:
            mock_search.return_value = GoogleCalendarEventsPage(items=[event])
            result = await search_calendar_events_native("foo", USER_ID)

        assert result.total_matches == 1
        assert result.matching_events[0].calendarId == "c1"
        assert result.matching_events[0].calendarTitle == "Work"

    async def test_a_failing_calendar_is_skipped_not_fatal(self, mock_proxy, mock_calendar_repo):
        mock_calendar_repo.get_for_user.return_value = None  # all calendars selected
        mock_proxy.return_value = {
            "items": [
                {"id": "c1", "summary": "Work"},
                {"id": "c2", "summary": "Home"},
            ]
        }
        good = GoogleCalendarEventResource(
            id="e2", start=GoogleCalendarEventDateTime(dateTime="2025-01-01T10:00")
        )
        responses = [RuntimeError("c1 exploded")]

        async def search(cal_id: str, *args: Any, **kwargs: Any) -> GoogleCalendarEventsPage:
            if isinstance(responses[0], Exception) and cal_id == "c1":
                raise responses[0]
            return GoogleCalendarEventsPage(items=[good] if cal_id == "c2" else [])

        with patch("app.services.calendar_service.search_events_in_calendar", side_effect=search):
            result = await search_calendar_events_native("foo", USER_ID)

        assert result.total_matches == 1
        assert result.matching_events[0].calendarId == "c2"
        assert result.searched_calendars == ["Work", "Home"]

    async def test_no_preferences_searches_every_calendar(self, mock_proxy, mock_calendar_repo):
        mock_calendar_repo.get_for_user.return_value = None
        mock_proxy.return_value = {
            "items": [
                {"id": "c1", "summary": "Work"},
                {"id": "c2", "summary": ""},
            ]
        }
        with patch(
            "app.services.calendar_service.search_events_in_calendar", new_callable=AsyncMock
        ) as mock_search:
            mock_search.return_value = GoogleCalendarEventsPage(items=[])
            result = await search_calendar_events_native("foo", USER_ID)

        assert [call.args[0] for call in mock_search.await_args_list] == ["c1", "c2"]
        # A calendar without a summary contributes an empty string, not None.
        assert result.searched_calendars == ["Work", ""]


class TestSearchArgumentPropagation:
    """Every search input must arrive intact at each seam: preference lookup, listing, and each search pass."""

    async def test_first_pass_forwards_user_query_and_bounds_exactly(
        self, mock_proxy, mock_calendar_repo
    ):
        mock_calendar_repo.get_for_user.return_value = None
        mock_proxy.return_value = {"items": [{"id": "c1", "summary": "Work"}]}
        with patch(
            "app.services.calendar_service.search_events_in_calendar", new_callable=AsyncMock
        ) as mock_search:
            mock_search.return_value = GoogleCalendarEventsPage(items=[])
            await search_calendar_events_native(
                "lunch", USER_ID, time_min="2025-01-01", time_max="2025-02-01"
            )

        # Preference lookup is keyed by the requesting user.
        mock_calendar_repo.get_for_user.assert_awaited_once_with(USER_ID)
        # The calendar listing ran for the requesting user.
        assert mock_proxy.call_args.args[0].user_id == USER_ID
        # The per-calendar search got every argument, positionally intact.
        assert last_await(mock_search).args == ("c1", "lunch", USER_ID)
        assert last_await(mock_search).kwargs == {
            "time_min": "2025-01-01",
            "time_max": "2025-02-01",
        }

    async def test_fallback_pass_forwards_user_query_and_bounds_exactly(
        self, mock_proxy, mock_calendar_repo
    ):
        mock_calendar_repo.get_for_user.return_value = _prefs(["c1"])
        mock_proxy.return_value = {
            "items": [
                {"id": "c1", "summary": "Work"},
                {"id": "c2", "summary": "Home"},
            ]
        }
        with patch(
            "app.services.calendar_service.search_events_in_calendar", new_callable=AsyncMock
        ) as mock_search:
            mock_search.return_value = GoogleCalendarEventsPage(items=[])
            await search_calendar_events_native(
                "lunch", USER_ID, time_min="2025-01-01", time_max="2025-02-01"
            )

        assert len(mock_search.await_args_list) == 2
        fallback_call = mock_search.await_args_list[1]
        assert fallback_call.args == ("c2", "lunch", USER_ID)
        assert fallback_call.kwargs == {"time_min": "2025-01-01", "time_max": "2025-02-01"}


class TestDeleteCalendarEventPins:
    async def test_missing_calendar_id_defaults_to_primary(self, mock_proxy):
        mock_proxy.return_value = {}
        # Omitted calendar id: the model defaults it to "primary".
        request = EventDeleteRequest(event_id="evt1")
        result = await delete_calendar_event(request, USER_ID)
        assert result.success is True
        assert result.message == "Event deleted successfully"
        request = last_await(mock_proxy).args[0]
        assert request.endpoint.endswith("/calendars/primary/events/evt1")
        assert request.method == "DELETE"

    async def test_given_calendar_id_is_used(self, mock_proxy):
        mock_proxy.return_value = {}
        request = EventDeleteRequest(event_id="evt1", calendar_id="cal-9")
        await delete_calendar_event(request, USER_ID)
        assert last_await(mock_proxy).args[0].endpoint.endswith("/calendars/cal-9/events/evt1")


class TestReadCalendarEvent:
    EVENT: ClassVar[dict[str, object]] = {"summary": "Standup", "status": "confirmed"}

    async def test_it_is_read_as_it_is_now(self, mock_proxy: AsyncMock) -> None:
        mock_proxy.return_value = self.EVENT

        event = await read_calendar_event(USER_ID, "team@x.co", "e1")

        assert event is not None and event.summary == "Standup"
        (asked,) = mock_proxy.await_args_list
        request = asked.args[0]
        assert (request.user_id, request.method) == (USER_ID, "GET")
        assert request.endpoint.endswith("/calendars/team%40x.co/events/e1")

    async def test_a_cancelled_one_is_none(self, mock_proxy: AsyncMock) -> None:
        mock_proxy.return_value = {**self.EVENT, "status": "cancelled"}
        assert await read_calendar_event(USER_ID, "primary", "e1") is None

    @pytest.mark.parametrize("status", [404, 410])
    async def test_a_deleted_one_is_none(self, mock_proxy: AsyncMock, status: int) -> None:
        mock_proxy.side_effect = _http_error(status)
        assert await read_calendar_event(USER_ID, "primary", "e1") is None

    async def test_any_other_refusal_is_raised(self, mock_proxy: AsyncMock) -> None:
        mock_proxy.side_effect = _http_error(500)
        with pytest.raises(HTTPException):
            await read_calendar_event(USER_ID, "primary", "e1")
