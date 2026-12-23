"""Unit tests for calendar Pydantic models."""

from pydantic import ValidationError
import pytest

from app.models.calendar_models import (
    AddRecurrenceInput,
    BaseCalendarEvent,
    BatchEventCreateRequest,
    BatchEventDeleteRequest,
    BatchEventUpdateRequest,
    CalendarEventsQueryRequest,
    CalendarPreferencesUpdateRequest,
    CalendarResponse,
    CreateEventInput,
    DeleteEventInput,
    EventCreateRequest,
    EventDeleteRequest,
    EventReference,
    EventUpdateRequest,
    FetchEventsInput,
    FindEventInput,
    GetDaySummaryInput,
    GetEventInput,
    GoogleCalendarEventResource,
    ListCalendarsInput,
    PatchEventInput,
    RecurrenceData,
    RecurrenceRule,
    SingleEventInput,
)
from tests.helpers import unchecked

# ---------------------------------------------------------------------------
# CalendarPreferencesUpdateRequest
# ---------------------------------------------------------------------------


class TestCalendarPreferencesUpdateRequest:
    def test_valid(self):
        m = CalendarPreferencesUpdateRequest(selected_calendars=["cal1", "cal2"])
        assert m.selected_calendars == ["cal1", "cal2"]

    def test_empty_list(self):
        m = CalendarPreferencesUpdateRequest(selected_calendars=[])
        assert m.selected_calendars == []

    def test_missing_field(self):
        with pytest.raises(ValidationError):
            unchecked(CalendarPreferencesUpdateRequest)()


# ---------------------------------------------------------------------------
# CalendarEventsQueryRequest
# ---------------------------------------------------------------------------


class TestCalendarEventsQueryRequest:
    def test_valid_minimal(self):
        m = CalendarEventsQueryRequest(selected_calendars=["primary"])
        assert m.selected_calendars == ["primary"]
        assert m.start_date is None
        assert m.end_date is None
        assert m.fetch_all is True
        assert m.max_results is None

    def test_valid_full(self):
        m = CalendarEventsQueryRequest(
            selected_calendars=["cal1"],
            start_date="2025-01-15",
            end_date="2025-02-15",
            fetch_all=False,
            max_results=50,
        )
        assert m.start_date == "2025-01-15"
        assert m.end_date == "2025-02-15"
        assert m.fetch_all is False
        assert m.max_results == 50

    @pytest.mark.parametrize(
        "date_val",
        ["2025-01-15", "2000-12-31", "2099-06-01"],
    )
    def test_valid_date_formats(self, date_val):
        m = CalendarEventsQueryRequest(selected_calendars=["cal1"], start_date=date_val)
        assert m.start_date == date_val

    @pytest.mark.parametrize(
        "date_val",
        ["01-15-2025", "2025/01/15", "Jan 15, 2025", "not-a-date", "2025-13-01"],
    )
    def test_invalid_date_formats(self, date_val):
        with pytest.raises(ValidationError):
            CalendarEventsQueryRequest(selected_calendars=["cal1"], start_date=date_val)

    def test_invalid_date_value(self):
        with pytest.raises(ValidationError):
            CalendarEventsQueryRequest(selected_calendars=["cal1"], start_date="2025-02-30")

    def test_none_dates_pass_through(self):
        m = CalendarEventsQueryRequest(selected_calendars=["cal1"], start_date=None, end_date=None)
        assert m.start_date is None
        assert m.end_date is None

    def test_invalid_start_date_exact_message(self):
        with pytest.raises(
            ValidationError,
            match=r"Invalid date format: 2025/01/15\. Use YYYY-MM-DD format\.",
        ):
            CalendarEventsQueryRequest(selected_calendars=["cal1"], start_date="2025/01/15")

    def test_valid_start_date_not_mutated(self):
        m = CalendarEventsQueryRequest(selected_calendars=["cal1"], start_date="2025-01-15")
        assert m.start_date == "2025-01-15"

    def test_invalid_date_value_exact_message(self):
        with pytest.raises(ValidationError, match=r"Invalid date: 2025-02-30"):
            CalendarEventsQueryRequest(selected_calendars=["cal1"], end_date="2025-02-30")

    def test_max_results_boundaries(self):
        m = CalendarEventsQueryRequest(selected_calendars=["cal1"], max_results=1)
        assert m.max_results == 1

        m = CalendarEventsQueryRequest(selected_calendars=["cal1"], max_results=250)
        assert m.max_results == 250

    @pytest.mark.parametrize("val", [0, -1, 251, 500])
    def test_max_results_out_of_range(self, val):
        with pytest.raises(ValidationError):
            CalendarEventsQueryRequest(selected_calendars=["cal1"], max_results=val)


# ---------------------------------------------------------------------------
# EventDeleteRequest
# ---------------------------------------------------------------------------


class TestEventDeleteRequest:
    def test_valid_minimal(self):
        m = EventDeleteRequest(event_id="evt1")
        assert m.event_id == "evt1"
        assert m.calendar_id == "primary"
        assert m.summary is None

    def test_valid_full(self):
        m = EventDeleteRequest(event_id="evt1", calendar_id="work", summary="Meeting")
        assert m.calendar_id == "work"
        assert m.summary == "Meeting"

    def test_missing_event_id(self):
        with pytest.raises(ValidationError):
            unchecked(EventDeleteRequest)()


# ---------------------------------------------------------------------------
# RecurrenceRule
# ---------------------------------------------------------------------------


class TestRecurrenceRule:
    def test_valid_daily(self):
        m = RecurrenceRule(frequency="DAILY")
        assert m.frequency == "DAILY"
        assert m.interval == 1

    def test_valid_weekly_with_days(self):
        m = RecurrenceRule(frequency="WEEKLY", by_day=["MO", "WE", "FR"])
        assert m.by_day == ["MO", "WE", "FR"]

    def test_valid_monthly_with_month_day(self):
        m = RecurrenceRule(frequency="MONTHLY", by_month_day=[1, 15])
        assert m.by_month_day == [1, 15]

    def test_valid_yearly_with_month(self):
        m = RecurrenceRule(frequency="YEARLY", by_month=[1, 6, 12])
        assert m.by_month == [1, 6, 12]

    def test_valid_with_count(self):
        m = RecurrenceRule(frequency="DAILY", count=10)
        assert m.count == 10

    def test_valid_with_until_date(self):
        m = RecurrenceRule(frequency="DAILY", until="2025-12-31")
        assert m.until == "2025-12-31"

    def test_valid_with_until_datetime(self):
        m = RecurrenceRule(frequency="DAILY", until="2025-12-31T23:59:59+00:00")
        assert m.until == "2025-12-31T23:59:59+00:00"

    def test_count_and_until_exclusive(self):
        with pytest.raises(ValidationError, match="Cannot specify both"):
            RecurrenceRule(frequency="DAILY", count=5, until="2025-12-31")

    @pytest.mark.parametrize("bad_day", ["XX", "monday", "M", ""])
    def test_invalid_by_day(self, bad_day):
        with pytest.raises(ValidationError, match="Invalid day value"):
            RecurrenceRule(frequency="WEEKLY", by_day=[bad_day])

    @pytest.mark.parametrize("bad_day", [0, 32, -1])
    def test_invalid_by_month_day(self, bad_day):
        with pytest.raises(ValidationError, match="Invalid day of month"):
            RecurrenceRule(frequency="MONTHLY", by_month_day=[bad_day])

    @pytest.mark.parametrize("bad_month", [0, 13, -1])
    def test_invalid_by_month(self, bad_month):
        with pytest.raises(ValidationError, match="Invalid month"):
            RecurrenceRule(frequency="YEARLY", by_month=[bad_month])

    def test_monthly_cannot_have_by_day_and_by_month_day(self):
        with pytest.raises(ValidationError, match="Cannot specify both"):
            RecurrenceRule(frequency="MONTHLY", by_day=["MO"], by_month_day=[15])

    def test_invalid_until_format(self):
        with pytest.raises(ValidationError, match="Invalid 'until' date format"):
            RecurrenceRule(frequency="DAILY", until="not-a-date")

    @pytest.mark.parametrize("freq", ["DAILY", "WEEKLY", "MONTHLY", "YEARLY"])
    def test_valid_frequencies(self, freq):
        m = RecurrenceRule(frequency=freq)
        assert m.frequency == freq

    def test_invalid_frequency(self):
        with pytest.raises(ValidationError):
            unchecked(RecurrenceRule)(frequency="HOURLY")

    def test_interval_must_be_ge_1(self):
        with pytest.raises(ValidationError):
            RecurrenceRule(frequency="DAILY", interval=0)

    def test_count_must_be_ge_1(self):
        with pytest.raises(ValidationError):
            RecurrenceRule(frequency="DAILY", count=0)

    def test_extra_fields_forbidden(self):
        with pytest.raises(ValidationError):
            unchecked(RecurrenceRule)(frequency="DAILY", unknown_field="x")

    def test_exclude_dates_valid(self):
        m = RecurrenceRule(frequency="DAILY", exclude_dates=["2025-01-01", "2025-06-15"])
        assert m.exclude_dates == ["2025-01-01", "2025-06-15"]

    def test_include_dates_valid(self):
        m = RecurrenceRule(frequency="DAILY", include_dates=["2025-03-01"])
        assert m.include_dates == ["2025-03-01"]

    @pytest.mark.parametrize("bad_date", ["01-01-2025", "2025/01/01", "not-a-date"])
    def test_invalid_exclude_dates(self, bad_date):
        with pytest.raises(ValidationError):
            RecurrenceRule(frequency="DAILY", exclude_dates=[bad_date])

    @pytest.mark.parametrize("bad_date", ["01-01-2025", "2025/01/01", "not-a-date"])
    def test_invalid_include_dates(self, bad_date):
        with pytest.raises(ValidationError):
            RecurrenceRule(frequency="DAILY", include_dates=[bad_date])

    def test_invalid_exclude_date_value(self):
        with pytest.raises(ValidationError):
            RecurrenceRule(frequency="DAILY", exclude_dates=["2025-02-30"])

    @pytest.mark.parametrize(
        ("field", "dates"),
        [
            ("exclude_dates", ["2025-01-15", "2025-06-02"]),
            ("include_dates", ["2025-03-08"]),
        ],
    )
    def test_valid_dates_survive_validation(self, field, dates):
        rule = RecurrenceRule(frequency="DAILY", **{field: dates})
        assert getattr(rule, field) == dates

    def test_invalid_exclude_date_format_exact_message(self):
        with pytest.raises(
            ValidationError,
            match=r"Invalid date format: not-a-date\. Use YYYY-MM-DD format\.",
        ):
            RecurrenceRule(frequency="DAILY", exclude_dates=["not-a-date"])

    def test_invalid_include_date_value_exact_message(self):
        with pytest.raises(ValidationError, match=r"Invalid date: 2025-02-31"):
            RecurrenceRule(frequency="DAILY", include_dates=["2025-02-31"])


# ---------------------------------------------------------------------------
# RecurrenceRule.to_rrule_string
# ---------------------------------------------------------------------------


class TestRecurrenceRuleToRruleString:
    def test_simple_daily(self):
        m = RecurrenceRule(frequency="DAILY")
        assert m.to_rrule_string() == "RRULE:FREQ=DAILY"

    def test_with_interval(self):
        m = RecurrenceRule(frequency="WEEKLY", interval=2, by_day=["MO", "FR"])
        result = m.to_rrule_string()
        assert "FREQ=WEEKLY" in result
        assert "INTERVAL=2" in result
        assert "BYDAY=MO,FR" in result

    def test_with_count(self):
        m = RecurrenceRule(frequency="DAILY", count=5)
        assert "COUNT=5" in m.to_rrule_string()

    def test_with_until_date(self):
        m = RecurrenceRule(frequency="DAILY", until="2025-12-31")
        result = m.to_rrule_string()
        assert "UNTIL=20251231" in result

    def test_with_until_datetime_utc(self):
        m = RecurrenceRule(frequency="DAILY", until="2025-12-31T23:59:59+00:00")
        result = m.to_rrule_string()
        assert "UNTIL=" in result
        assert "Z" in result

    def test_with_until_datetime_utc_exact_value(self):
        m = RecurrenceRule(frequency="DAILY", until="2025-12-31T23:59:59+00:00")
        assert m.to_rrule_string() == "RRULE:FREQ=DAILY;UNTIL=20251231T235959Z"

    def test_with_until_datetime_non_utc(self):
        m = RecurrenceRule(frequency="DAILY", until="2025-06-15T10:00:00+05:30")
        result = m.to_rrule_string()
        assert "UNTIL=" in result

    def test_with_until_datetime_non_utc_exact_value(self):
        """An offset is converted to UTC, not relabelled: 10:00+05:30 is 04:30Z."""
        m = RecurrenceRule(frequency="DAILY", until="2025-06-15T10:00:00+05:30")
        assert m.to_rrule_string() == "RRULE:FREQ=DAILY;UNTIL=20250615T043000Z"

    def test_with_until_datetime_z_suffix_exact_value(self):
        m = RecurrenceRule(frequency="DAILY", until="2025-12-31T23:59:59Z")
        assert m.to_rrule_string() == "RRULE:FREQ=DAILY;UNTIL=20251231T235959Z"

    def test_z_suffix_and_plus_zero_produce_same_compact_value(self):
        z = RecurrenceRule(frequency="DAILY", until="2025-12-31T23:59:59Z").to_rrule_string()
        plus = RecurrenceRule(
            frequency="DAILY", until="2025-12-31T23:59:59+00:00"
        ).to_rrule_string()
        assert z == plus == "RRULE:FREQ=DAILY;UNTIL=20251231T235959Z"

    def test_with_by_month_day(self):
        m = RecurrenceRule(frequency="MONTHLY", by_month_day=[1, 15])
        assert "BYMONTHDAY=1,15" in m.to_rrule_string()

    def test_with_by_month(self):
        m = RecurrenceRule(frequency="YEARLY", by_month=[3, 9])
        assert "BYMONTH=3,9" in m.to_rrule_string()

    def test_interval_1_not_in_output(self):
        m = RecurrenceRule(frequency="DAILY", interval=1)
        assert "INTERVAL" not in m.to_rrule_string()


class TestUntilRruleValueUnparseableFallbacks:
    """The RFC 5545 formatter's fallbacks for until values that slip past validation: a bare date degrades to its compact form, an unparseable datetime passes through verbatim."""

    def test_unparseable_bare_date_degrades_to_its_compact_form(self):
        m = RecurrenceRule.model_construct(frequency="DAILY", until="31-12-2025")
        assert "UNTIL=31122025" in m.to_rrule_string()

    def test_unparseable_datetime_is_passed_through_verbatim(self):
        m = RecurrenceRule.model_construct(frequency="DAILY", until="31/12/2025T10:00")
        assert "UNTIL=31/12/2025T10:00" in m.to_rrule_string()


# ---------------------------------------------------------------------------
# RecurrenceData
# ---------------------------------------------------------------------------


class TestRecurrenceData:
    def test_valid(self):
        rule = RecurrenceRule(frequency="DAILY")
        m = RecurrenceData(rrule=rule)
        assert m.rrule.frequency == "DAILY"

    def test_to_google_calendar_format_basic(self):
        rule = RecurrenceRule(frequency="WEEKLY", by_day=["MO"])
        m = RecurrenceData(rrule=rule)
        result = m.to_google_calendar_format()
        assert len(result) == 1
        assert result[0].startswith("RRULE:")

    def test_to_google_calendar_format_with_include_dates(self):
        rule = RecurrenceRule(frequency="DAILY", include_dates=["2025-06-01", "2025-07-01"])
        m = RecurrenceData(rrule=rule)
        result = m.to_google_calendar_format()
        assert len(result) == 2
        rdate = [r for r in result if r.startswith("RDATE")]
        assert len(rdate) == 1
        assert "20250601" in rdate[0]
        assert "20250701" in rdate[0]

    def test_to_google_calendar_format_with_exclude_dates(self):
        rule = RecurrenceRule(frequency="DAILY", exclude_dates=["2025-06-10"])
        m = RecurrenceData(rrule=rule)
        result = m.to_google_calendar_format()
        exdate = [r for r in result if r.startswith("EXDATE")]
        assert len(exdate) == 1
        assert "20250610" in exdate[0]

    def test_to_google_calendar_format_with_both_dates(self):
        rule = RecurrenceRule(
            frequency="DAILY",
            include_dates=["2025-01-01"],
            exclude_dates=["2025-01-02"],
        )
        m = RecurrenceData(rrule=rule)
        result = m.to_google_calendar_format()
        assert len(result) == 3

    def test_extra_fields_forbidden(self):
        rule = RecurrenceRule(frequency="DAILY")
        with pytest.raises(ValidationError):
            unchecked(RecurrenceData)(rrule=rule, unknown="x")


# ---------------------------------------------------------------------------
# EventUpdateRequest
# ---------------------------------------------------------------------------


class TestEventUpdateRequest:
    def test_valid_minimal(self):
        m = EventUpdateRequest(event_id="evt1")
        assert m.event_id == "evt1"
        assert m.calendar_id == "primary"
        assert m.summary is None

    def test_valid_full(self):
        rule = RecurrenceRule(frequency="WEEKLY", by_day=["TU"])
        m = EventUpdateRequest(
            event_id="evt1",
            calendar_id="work",
            summary="Updated",
            description="Desc",
            start="2025-06-01T10:00:00",
            end="2025-06-01T11:00:00",
            is_all_day=False,
            timezone="America/New_York",
            timezone_offset="+05:00",
            original_summary="Original",
            recurrence=RecurrenceData(rrule=rule),
        )
        assert m.summary == "Updated"
        assert m.recurrence is not None

    def test_missing_event_id(self):
        with pytest.raises(ValidationError):
            unchecked(EventUpdateRequest)()


# ---------------------------------------------------------------------------
# BaseCalendarEvent
# ---------------------------------------------------------------------------


class TestBaseCalendarEvent:
    def test_valid_minimal(self):
        m = BaseCalendarEvent(summary="Test")
        assert m.summary == "Test"
        assert m.description == ""
        assert m.is_all_day is False
        assert m.calendar_id is None
        assert m.recurrence is None
        assert m.attendees is None
        assert m.create_meeting_room is False

    def test_extra_fields_ignored(self):
        m = unchecked(BaseCalendarEvent)(summary="Test", unknown_field="ignored")
        assert not hasattr(m, "unknown_field")

    def test_missing_summary(self):
        with pytest.raises(ValidationError):
            unchecked(BaseCalendarEvent)()


# ---------------------------------------------------------------------------
# EventCreateRequest
# ---------------------------------------------------------------------------


class TestEventCreateRequest:
    def test_valid_timed(self):
        m = EventCreateRequest(
            summary="Meeting",
            start="2025-06-01T10:00:00",
            end="2025-06-01T11:00:00",
        )
        assert m.start == "2025-06-01T10:00:00"

    def test_valid_all_day(self):
        m = EventCreateRequest(
            summary="Holiday",
            start="2025-06-01",
            end="2025-06-01",
            is_all_day=True,
        )
        assert m.is_all_day is True

    def test_valid_unpadded_date_is_accepted(self):
        """The fromisoformat parser rejects "2025-6-1"; the strptime %Y-%m-%d fallback accepts it."""
        m = EventCreateRequest(
            summary="Holiday",
            start="2025-6-1",
            end="2025-6-1",
            is_all_day=True,
        )
        assert m.is_all_day is True

    def test_start_after_end_raises(self):
        with pytest.raises(ValidationError, match="Start time must be before end time"):
            EventCreateRequest(
                summary="Bad",
                start="2025-06-01T12:00:00",
                end="2025-06-01T10:00:00",
            )

    def test_start_equals_end_raises(self):
        with pytest.raises(ValidationError, match="Start time must be before end time"):
            EventCreateRequest(
                summary="Bad",
                start="2025-06-01T10:00:00",
                end="2025-06-01T10:00:00",
            )

    @pytest.mark.parametrize(
        "times", [{}, {"start": "2025-06-01T10:00:00"}, {"end": "2025-06-01T10:00:00"}]
    )
    def test_a_timed_event_without_both_times_is_refused_as_invalid_input(
        self, times: dict[str, str]
    ) -> None:
        """It used to crash with a TypeError, so the caller got a 500 instead of a 422."""
        with pytest.raises(ValidationError, match="needs a start and an end"):
            EventCreateRequest.model_validate({"summary": "Bad", **times})

    def test_invalid_time_format(self):
        with pytest.raises(ValidationError, match="must be in ISO format"):
            EventCreateRequest(summary="Bad", start="not-a-time", end="also-bad")

    def test_all_day_event_start_after_end_ok(self):
        # For all-day events, start >= end is allowed (no time comparison)
        m = EventCreateRequest(
            summary="Holiday",
            start="2025-06-02",
            end="2025-06-01",
            is_all_day=True,
        )
        assert m.is_all_day is True

    def test_valid_with_timezone(self):
        m = EventCreateRequest(
            summary="Meeting",
            start="2025-06-01T10:00:00+05:30",
            end="2025-06-01T11:00:00+05:30",
            timezone="Asia/Kolkata",
        )
        assert m.timezone == "Asia/Kolkata"


# ---------------------------------------------------------------------------
# BatchEventCreateRequest / BatchEventUpdateRequest / BatchEventDeleteRequest
# ---------------------------------------------------------------------------


class TestBatchRequests:
    def test_batch_create(self):
        event = EventCreateRequest(
            summary="A", start="2025-06-01T10:00:00", end="2025-06-01T11:00:00"
        )
        m = BatchEventCreateRequest(events=[event])
        assert len(m.events) == 1

    def test_batch_update(self):
        event = EventUpdateRequest(event_id="evt1", summary="Updated")
        m = BatchEventUpdateRequest(events=[event])
        assert len(m.events) == 1

    def test_batch_delete(self):
        event = EventDeleteRequest(event_id="evt1")
        m = BatchEventDeleteRequest(events=[event])
        assert len(m.events) == 1

    def test_batch_create_empty(self):
        # Pydantic allows empty list since there's no min_length constraint
        m = BatchEventCreateRequest(events=[])
        assert m.events == []


# ---------------------------------------------------------------------------
# SingleEventInput
# ---------------------------------------------------------------------------


class TestSingleEventInput:
    def test_valid_minimal(self):
        m = SingleEventInput(summary="Test", start_datetime="2025-06-01T10:00:00")
        assert m.summary == "Test"
        assert m.end_datetime is None
        assert m.calendar_id == "primary"
        assert m.is_all_day is False
        assert m.create_meeting_room is False

    def test_valid_full(self):
        m = SingleEventInput(
            summary="Full Event",
            start_datetime="2025-06-01T10:00:00",
            end_datetime="2025-06-01T12:15:00",
            calendar_id="work",
            description="Description",
            location="Office",
            attendees=["a@b.com"],
            is_all_day=False,
            create_meeting_room=True,
        )
        assert m.end_datetime == "2025-06-01T12:15:00"
        assert m.location == "Office"


# ---------------------------------------------------------------------------
# CreateEventInput
# ---------------------------------------------------------------------------


class TestCreateEventInput:
    def test_valid(self):
        event = SingleEventInput(summary="A", start_datetime="2025-06-01T10:00:00")
        m = CreateEventInput(events=[event])
        assert len(m.events) == 1

    def test_missing_events(self):
        with pytest.raises(ValidationError):
            unchecked(CreateEventInput)()


# ---------------------------------------------------------------------------
# ListCalendarsInput
# ---------------------------------------------------------------------------


class TestListCalendarsInput:
    def test_default(self):
        m = ListCalendarsInput()
        assert m.short is True

    def test_short_false(self):
        m = ListCalendarsInput(short=False)
        assert m.short is False


# ---------------------------------------------------------------------------
# FetchEventsInput
# ---------------------------------------------------------------------------


class TestFetchEventsInput:
    def test_defaults(self):
        m = FetchEventsInput()
        # Defaults to None ("all selected calendars"); the field also accepts an
        # explicit None, which the tool contract tells the model to send.
        assert m.calendar_ids is None
        assert FetchEventsInput(calendar_ids=None).calendar_ids is None
        assert m.time_min is None
        assert m.time_max is None
        assert m.max_results == 30

    def test_max_results_boundaries(self):
        m = FetchEventsInput(max_results=1)
        assert m.max_results == 1
        m = FetchEventsInput(max_results=250)
        assert m.max_results == 250

    @pytest.mark.parametrize("val", [0, -1, 251])
    def test_max_results_out_of_range(self, val):
        with pytest.raises(ValidationError):
            FetchEventsInput(max_results=val)


# ---------------------------------------------------------------------------
# GetDaySummaryInput
# ---------------------------------------------------------------------------


class TestGetDaySummaryInput:
    def test_date_is_unset_by_default(self):
        # Deliberately not datetime.now(): "today" depends on the user's home
        # timezone, which only the tool knows, so the model must leave it unset.
        m = GetDaySummaryInput()
        assert m.date is None

    def test_custom_date(self):
        m = GetDaySummaryInput(date="2025-03-15")
        assert m.date == "2025-03-15"


# ---------------------------------------------------------------------------
# FindEventInput
# ---------------------------------------------------------------------------


class TestFindEventInput:
    def test_valid_minimal(self):
        m = FindEventInput(query="standup")
        assert m.query == "standup"
        assert m.calendar_id == "primary"

    def test_valid_full(self):
        m = FindEventInput(
            query="standup",
            calendar_id="work",
            time_min="2025-01-01T00:00:00",
            time_max="2025-12-31T23:59:59",
        )
        assert m.calendar_id == "work"

    def test_missing_query(self):
        with pytest.raises(ValidationError):
            unchecked(FindEventInput)()


# ---------------------------------------------------------------------------
# EventReference / GetEventInput / DeleteEventInput
# ---------------------------------------------------------------------------


class TestEventReference:
    def test_valid_minimal(self):
        m = EventReference(event_id="evt1")
        assert m.event_id == "evt1"
        assert m.calendar_id == "primary"

    def test_valid_with_calendar(self):
        m = EventReference(event_id="evt1", calendar_id="work")
        assert m.calendar_id == "work"


class TestGetEventInput:
    def test_valid(self):
        ref = EventReference(event_id="evt1")
        m = GetEventInput(events=[ref])
        assert len(m.events) == 1


class TestDeleteEventInput:
    def test_valid(self):
        ref = EventReference(event_id="evt1")
        m = DeleteEventInput(events=[ref])
        assert m.send_updates == "all"

    def test_custom_send_updates(self):
        ref = EventReference(event_id="evt1")
        m = DeleteEventInput(events=[ref], send_updates="none")
        assert m.send_updates == "none"


# ---------------------------------------------------------------------------
# PatchEventInput
# ---------------------------------------------------------------------------


class TestPatchEventInput:
    def test_valid_minimal(self):
        m = PatchEventInput(event_id="evt1")
        assert m.event_id == "evt1"
        assert m.calendar_id == "primary"
        assert m.summary is None

    def test_valid_full(self):
        m = PatchEventInput(
            event_id="evt1",
            calendar_id="work",
            summary="New Title",
            description="New Desc",
            start_datetime="2025-06-01T10:00:00",
            end_datetime="2025-06-01T11:00:00",
            location="Room A",
            attendees=["a@b.com"],
            send_updates="externalOnly",
        )
        assert m.location == "Room A"
        assert m.send_updates == "externalOnly"


# ---------------------------------------------------------------------------
# AddRecurrenceInput
# ---------------------------------------------------------------------------


class TestAddRecurrenceInput:
    def test_valid_minimal(self):
        m = AddRecurrenceInput(event_id="evt1", frequency="DAILY")
        assert m.interval == 1
        assert m.count == 0
        assert m.until_date == ""
        assert m.by_day == []

    def test_valid_full(self):
        m = AddRecurrenceInput(
            event_id="evt1",
            calendar_id="work",
            frequency="WEEKLY",
            interval=2,
            count=10,
            by_day=["MO", "FR"],
        )
        assert m.interval == 2
        assert m.by_day == ["MO", "FR"]

    def test_count_and_until_exclusive(self):
        with pytest.raises(ValidationError, match="Cannot specify both"):
            AddRecurrenceInput(
                event_id="evt1",
                frequency="DAILY",
                count=5,
                until_date="2025-12-31",
            )

    @pytest.mark.parametrize("bad_day", ["XX", "monday", ""])
    def test_invalid_by_day(self, bad_day):
        with pytest.raises(ValidationError, match="Invalid day"):
            AddRecurrenceInput(event_id="evt1", frequency="WEEKLY", by_day=[bad_day])

    def test_interval_min_boundary(self):
        m = AddRecurrenceInput(event_id="evt1", frequency="DAILY", interval=1)
        assert m.interval == 1

    def test_interval_zero_invalid(self):
        with pytest.raises(ValidationError):
            AddRecurrenceInput(event_id="evt1", frequency="DAILY", interval=0)

    @pytest.mark.parametrize("freq", ["DAILY", "WEEKLY", "MONTHLY", "YEARLY"])
    def test_valid_frequencies(self, freq):
        m = AddRecurrenceInput(event_id="evt1", frequency=freq)
        assert m.frequency == freq

    def test_invalid_frequency(self):
        with pytest.raises(ValidationError):
            unchecked(AddRecurrenceInput)(event_id="evt1", frequency="HOURLY")


_GOOGLE_EVENT: dict[str, object] = {
    "id": "evt-1",
    "organizer": {"email": "sam@x.test", "displayName": "Sam"},
    "attendees": [
        {"email": "ada@x.test", "self": True, "responseStatus": "tentative", "optional": True},
        {"email": "sam@x.test", "responseStatus": "accepted"},
        {"email": "room@x.test", "resource": True},
    ],
    "status": "confirmed",
}


class TestGoogleCalendarEventResource:
    def test_the_people_on_an_event_reach_the_client_exactly_as_google_sent_them(self):
        event = GoogleCalendarEventResource.model_validate(_GOOGLE_EVENT)

        assert event.model_dump() == _GOOGLE_EVENT
        assert event.model_dump(mode="json", by_alias=True) == _GOOGLE_EVENT

    def test_the_owners_answer_the_organizer_and_the_guests_are_read_from_the_people(self):
        event = GoogleCalendarEventResource.model_validate(_GOOGLE_EVENT)

        assert (event.response, event.organizer_name, event.guests) == (
            CalendarResponse.TENTATIVE,
            "Sam",
            1,
        )


def test_a_timed_event_without_an_end_is_refused_in_these_words() -> None:
    with pytest.raises(ValidationError) as refused:
        EventCreateRequest(summary="Meeting", start="2026-01-01T10:00:00")

    assert refused.value.errors()[0]["msg"] == "Value error, A timed event needs a start and an end"
