from datetime import datetime
from enum import StrEnum
import re
from typing import Literal, cast

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    GetJsonSchemaHandler,
    SerializerFunctionWrapHandler,
    ValidationInfo,
    field_validator,
    model_serializer,
    model_validator,
)
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema

from app.constants.calendar import BookingIntent, BookingKind
from app.models.document_models import OwnedDocument
from app.models.wire_models import WireModel
from app.schemas.common import ResponseModel
from app.utils.timezone import ValidTimezone


class ProposalConfirmResponse(ResponseModel):
    """Result of confirming one mail-proposed calendar event."""

    todo_id: str
    event_id: str | None = None
    confirmed: bool = False


class CalendarPreferencesUpdateRequest(BaseModel):
    """Request to replace the user's selected-calendar preference set."""

    selected_calendars: list[str] | None = None
    prep_lead_minutes: int | None = Field(default=None, ge=1, le=1440)
    packet_lead_minutes: int | None = Field(default=None, ge=1, le=1440)
    auto_add_provider_bookings: bool | None = None
    all_day_reminders: bool | None = None


class GooglePassthroughModel(BaseModel):
    """Base for Google payloads that GAIA forwards to the web client verbatim.

    Subclasses declare only the fields GAIA reads or writes and rely on
    ``extra="allow"`` for the rest of Google's schema. Serialization drops any
    declared field that was never set, so the payload the client receives contains
    exactly the keys Google sent (plus anything GAIA explicitly assigned) — a
    declared-but-absent field must not surface as an invented ``null``.
    """

    model_config = ConfigDict(extra="allow")

    @model_serializer(mode="wrap")
    def _drop_unset_fields(self, handler: SerializerFunctionWrapHandler) -> dict[str, object]:
        dumped = handler(self)
        # A set field is emitted under its name or its alias, whichever the dump asked for.
        sent = self.model_fields_set | {
            field.alias
            for name, field in type(self).model_fields.items()
            if field.alias and name in self.model_fields_set
        }
        return {key: value for key, value in dumped.items() if key in sent}

    @classmethod
    def __get_pydantic_json_schema__(
        cls, core_schema: CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        """The declared fields plus ``additionalProperties`` — not the serializer's ``dict``.

        The wrap serializer above only narrows *which* keys are emitted; without
        this, Pydantic documents the output as its bare ``dict`` return type and
        every generated client type loses the fields GAIA declares.
        """
        without_serializer = dict(core_schema)
        without_serializer.pop("serialization", None)
        return handler(cast(CoreSchema, without_serializer))


class GoogleCalendarEventDateTime(GooglePassthroughModel):
    """The ``start``/``end`` object of a Google Calendar ``events`` resource.

    An event carries either ``date`` (all-day) or ``dateTime`` + ``timeZone``; both
    are declared optional so a single type covers both.
    """

    date: str | None = None
    dateTime: str | None = None
    timeZone: str | None = None


class CalendarResponse(StrEnum):
    """How the calendar's owner stands on an event: their own, accepted, tentative or unanswered."""

    #: They organized it, or it has no guests: nothing to answer.
    OWN = "own"
    ACCEPTED = "accepted"
    TENTATIVE = "tentative"
    NEEDS_ACTION = "needs_action"
    DECLINED = "declined"


_GOOGLE_RESPONSES: dict[str, CalendarResponse] = {
    "accepted": CalendarResponse.ACCEPTED,
    "tentative": CalendarResponse.TENTATIVE,
    "needsAction": CalendarResponse.NEEDS_ACTION,
    "declined": CalendarResponse.DECLINED,
}
#: The responses that hold the owner's time: meetings they will be in.
ATTENDED_RESPONSES: frozenset[CalendarResponse] = frozenset(
    {CalendarResponse.OWN, CalendarResponse.ACCEPTED}
)


class GoogleCalendarPerson(GooglePassthroughModel):
    """An event's organizer or one of its attendees; Google marks the calendar's owner self."""

    #: Google's own key, self, is what reaches the client, whichever way a dump is asked for.
    model_config = ConfigDict(extra="allow", serialize_by_alias=True)

    is_self: bool = Field(default=False, alias="self")
    email: str | None = None
    displayName: str | None = None
    responseStatus: str | None = None
    resource: bool = False


class GoogleCalendarEventResource(GooglePassthroughModel):
    """A single Google Calendar ``events`` resource, forwarded to the client verbatim.

    Only the fields GAIA itself reads (filtering, sorting, display) or injects
    (``calendarId``/``calendarTitle``) are declared. Google owns the rest of this
    schema and varies it by event type, so everything else passes through untouched
    rather than guessing at a structure that would silently drop fields the web
    client reads.
    """

    id: str | None = None
    summary: str | None = None
    description: str | None = None
    location: str | None = None
    status: str | None = None
    eventType: str | None = None
    start: GoogleCalendarEventDateTime | None = None
    end: GoogleCalendarEventDateTime | None = None
    recurrence: list[str] | None = None
    htmlLink: str | None = None
    # Injected by GAIA when events are merged across several calendars; absent from
    # a raw single-event response.
    calendarId: str | None = None
    calendarTitle: str | None = None
    organizer: GoogleCalendarPerson | None = None
    attendees: list[GoogleCalendarPerson] | None = None

    @property
    def declined_by_user(self) -> bool:
        """Whether the calendar's owner declined it: Google marks their own attendee row self."""
        return self.response is CalendarResponse.DECLINED

    @property
    def response(self) -> CalendarResponse:
        """Return how the owner answered: their attendee row's status; their own event when they organize it or none is theirs."""
        if self.organizer is not None and self.organizer.is_self:
            return CalendarResponse.OWN
        mine = next((a for a in self.attendees or [] if a.is_self), None)
        status = mine.responseStatus if mine is not None else None
        return (
            _GOOGLE_RESPONSES.get(status, CalendarResponse.OWN) if status else CalendarResponse.OWN
        )

    @property
    def organizer_name(self) -> str | None:
        """Return who organized it when that is someone else: their name, else their email."""
        if self.organizer is None or self.organizer.is_self:
            return None
        return self.organizer.displayName or self.organizer.email or None

    @property
    def guests(self) -> int:
        """Return how many people besides the owner are invited, rooms and resources left out."""
        return sum(1 for a in self.attendees or [] if not a.is_self and not a.resource)


class GoogleCalendarEventsPage(BaseModel):
    """One page of Google's ``events.list`` response.

    Internal only — the service unpacks ``items``/``nextPageToken`` and never
    forwards this envelope to a client.
    """

    model_config = ConfigDict(extra="allow")

    items: list[GoogleCalendarEventResource] = Field(default_factory=list)
    nextPageToken: str | None = None


class GoogleApiErrorDetail(BaseModel):
    """The `error` object of a Google API error body; only its message is read."""

    model_config = ConfigDict(extra="ignore")

    message: str | None = None


class GoogleApiErrorBody(BaseModel):
    """A Google API error body; OAuth endpoints send `error` as a bare string."""

    model_config = ConfigDict(extra="ignore")

    error: GoogleApiErrorDetail | str | None = None


class GoogleCalendarListEntry(GooglePassthroughModel):
    """One entry of Google's ``calendarList.list`` payload, forwarded to the client
    verbatim.

    Declared: the fields the service and the web calendar picker read. Everything
    else Google sends rides through as extras and is projected into
    ``CalendarSummary`` where it is needed.
    """

    id: str
    summary: str | None = None
    description: str | None = None
    backgroundColor: str | None = None
    primary: bool | None = None


class CalendarSummary(BaseModel):
    """Trimmed calendar-list entry — the four fields GAIA's agent tools and colour
    maps need, without the rest of Google's envelope."""

    id: str | None = None
    summary: str | None = None
    description: str | None = None
    backgroundColor: str | None = None


class CalendarListResponse(ResponseModel):
    """Response for ``GET /calendar/list`` — Google's ``calendarList.list`` payload.

    ``extra="allow"`` keeps the envelope keys Google sends alongside ``items``
    (``kind``, ``etag``, ``nextSyncToken``).
    """

    model_config = ConfigDict(extra="allow")

    items: list[GoogleCalendarListEntry] = Field(default_factory=list)


class CalendarEventsResponse(BaseModel):
    """Response for the multi-calendar reads (``POST /calendar/events/query`` and
    ``GET /calendar/events``)."""

    events: list[GoogleCalendarEventResource]
    selected_calendars: list[str] = Field(serialization_alias="selectedCalendars")
    has_more: bool
    calendars_truncated: list[str]
    #: Selected calendars whose events could not be read; their events are missing.
    calendars_failed: list[str] = Field(default_factory=list)


class CalendarEventPageResponse(BaseModel):
    """Response for ``GET /calendar/{calendar_id}/events``."""

    events: list[GoogleCalendarEventResource]
    next_page_token: str | None = Field(default=None, serialization_alias="nextPageToken")


class CalendarEventFetchResult(WireModel):
    """Result of paging one calendar's events to exhaustion — internal to the
    calendar service."""

    items: list[GoogleCalendarEventResource]
    truncated: bool
    total_fetched: int


class CalendarEventDisplay(BaseModel):
    """Flattened event shape streamed to the web client as ``calendar_fetch_data``."""

    summary: str
    start_time: str
    end_time: str
    calendar_name: str
    background_color: str


class CalendarListCard(ResponseModel):
    """One calendar in the calendar_list_fetch_data card."""

    name: str | None
    id: str | None
    description: str | None
    backgroundColor: str | None


class CalendarSearchResult(WireModel):
    """Result of a native Google Calendar search across the user's calendars."""

    query: str
    matching_events: list[GoogleCalendarEventResource]
    total_matches: int
    total_events_searched: int
    searched_calendars: list[str]


class GoogleConferenceSolutionKey(BaseModel):
    """The conference type (e.g. ``hangoutsMeet``) in a Google conference request."""

    type: str


class GoogleConferenceCreateRequest(WireModel):
    """Google ``conferenceData.createRequest`` — asks Google to mint a Meet link."""

    requestId: str
    conferenceSolutionKey: GoogleConferenceSolutionKey


class GoogleConferenceData(WireModel):
    """``conferenceData`` asking Google to attach a Meet link to a new event."""

    createRequest: GoogleConferenceCreateRequest


class GoogleCalendarAttendee(BaseModel):
    """A single attendee on a Google Calendar event write."""

    email: str


class GoogleCalendarEventWrite(BaseModel):
    """Request body GAIA sends to Google's ``events.insert`` / ``events.update`` /
    ``events.patch``.

    Every field is optional because a patch carries only what the caller supplied.
    Serialized with ``exclude_none=True`` so an unset field is omitted rather than
    sent as an explicit ``null``, which Google rejects.
    """

    summary: str | None = None
    description: str | None = None
    location: str | None = None
    start: GoogleCalendarEventDateTime | None = None
    end: GoogleCalendarEventDateTime | None = None
    recurrence: list[str] | None = None
    attendees: list[GoogleCalendarAttendee] | None = None
    conferenceData: GoogleConferenceData | None = None


class CalendarPreferencesResponse(BaseModel):
    """Response for ``GET /calendar/preferences``."""

    selected_calendars: list[str] = Field(serialization_alias="selectedCalendars")
    prep_lead_minutes: int = Field(default=60, serialization_alias="prepLeadMinutes")
    packet_lead_minutes: int = Field(default=10, serialization_alias="packetLeadMinutes")
    auto_add_provider_bookings: bool = Field(
        default=True, serialization_alias="autoAddProviderBookings"
    )
    all_day_reminders: bool = Field(default=True, serialization_alias="allDayReminders")


class CalendarPreferencesUpdateResponse(BaseModel):
    """Response for ``PUT /calendar/preferences``."""

    message: str


class EventDeleteResponse(BaseModel):
    """Response for ``DELETE /calendar/event``."""

    success: bool
    message: str


class BatchEventCreateFailure(BaseModel):
    """One failed entry of a batch create — identified by summary, since a failed
    create never produced an event id."""

    event: str
    error: str


class BatchEventFailure(BaseModel):
    """One failed entry of a batch update or delete."""

    event_id: str
    error: str


class BatchEventDeleteSuccess(BaseModel):
    """One successfully deleted entry of a batch delete."""

    event_id: str
    calendar_id: str


class BatchEventCreateResponse(BaseModel):
    """Response for ``POST /calendar/events/batch``."""

    successful: list[GoogleCalendarEventResource]
    failed: list[BatchEventCreateFailure]


class BatchEventUpdateResponse(BaseModel):
    """Response for ``PUT /calendar/events/batch``."""

    successful: list[GoogleCalendarEventResource]
    failed: list[BatchEventFailure]


class BatchEventDeleteResponse(BaseModel):
    """Response for ``DELETE /calendar/events/batch``."""

    successful: list[BatchEventDeleteSuccess]
    failed: list[BatchEventFailure]


class CalendarEventsQueryRequest(BaseModel):
    """Request model for querying calendar events via POST to avoid URL length limits."""

    selected_calendars: list[str] = Field(
        ..., description="List of calendar IDs to fetch events from"
    )
    start_date: str | None = Field(None, description="Start date in YYYY-MM-DD format")
    end_date: str | None = Field(None, description="End date in YYYY-MM-DD format")
    fetch_all: bool = Field(
        True,
        description="Fetch ALL events in range (true) or limit per calendar (false)",
    )
    max_results: int | None = Field(
        None,
        ge=1,
        le=250,
        description="Max events per calendar (only used if fetch_all=false)",
    )

    @field_validator("start_date", "end_date")
    @classmethod
    def validate_date_format(cls, v: str | None) -> str | None:
        """Validate date format is YYYY-MM-DD and date is valid."""
        if v is not None:
            date_pattern = re.compile(r"^\d{4}-\d{2}-\d{2}$")
            if not date_pattern.match(v):
                raise ValueError(f"Invalid date format: {v}. Use YYYY-MM-DD format.")
            try:
                datetime.fromisoformat(v)
            except ValueError as e:
                raise ValueError(f"Invalid date: {v}") from e
        return v


class EventDeleteRequest(BaseModel):
    """Request to delete one event, identified by id and calendar."""

    event_id: str = Field(..., title="Event ID to delete")
    calendar_id: str = Field(default="primary", title="Calendar ID containing the event")
    summary: str | None = Field(default=None, title="Event summary for confirmation")


class BatchEventDeleteRequest(BaseModel):
    """A batch of events to delete in one call."""

    events: list[EventDeleteRequest] = Field(..., title="List of events to delete")


class RecurrenceRule(WireModel):
    """Recurrence rule (RRULE) for a recurring event following RFC 5545."""

    frequency: Literal["DAILY", "WEEKLY", "MONTHLY", "YEARLY"] = Field(
        ..., title="Frequency of repetition"
    )
    interval: int | None = Field(1, title="Interval between occurrences", ge=1)
    count: int | None = Field(None, title="Number of occurrences", ge=1)
    until: str | None = Field(
        None, title="End date in ISO format (YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS±HH:MM)"
    )
    by_day: list[str] | None = Field(None, title="Days of week (SU, MO, TU, WE, TH, FR, SA)")
    by_month_day: list[int] | None = Field(
        None,
        title="Days of month (1-31)",
    )
    by_month: list[int] | None = Field(None, title="Months of year (1-12)")

    exclude_dates: list[str] | None = Field(None, title="Dates to exclude (in YYYY-MM-DD format)")
    include_dates: list[str] | None = Field(
        None, title="Additional dates to include (in YYYY-MM-DD format)"
    )

    @field_validator("by_day")
    @classmethod
    def validate_by_day(cls, v: list[str] | None) -> list[str] | None:
        if v:
            valid_days = {"SU", "MO", "TU", "WE", "TH", "FR", "SA"}
            for day in v:
                if day not in valid_days:
                    raise ValueError(f"Invalid day value: {day}. Must be one of {valid_days}")
        return v

    @field_validator("by_month_day")
    @classmethod
    def validate_by_month_day(cls, v: list[int] | None) -> list[int] | None:
        if v:
            for day in v:
                if day < 1 or day > 31:
                    raise ValueError(f"Invalid day of month: {day}. Must be between 1 and 31")
        return v

    @field_validator("by_month")
    @classmethod
    def validate_by_month(cls, v: list[int] | None) -> list[int] | None:
        if v:
            for month in v:
                if month < 1 or month > 12:
                    raise ValueError(f"Invalid month: {month}. Must be between 1 and 12")
        return v

    @model_validator(mode="after")
    def validate_recurrence(self) -> "RecurrenceRule":
        if self.count is not None and self.until is not None:
            raise ValueError("Cannot specify both 'count' and 'until' in a recurrence rule")

        if self.until:
            try:
                # Both a bare date and a full datetime (with or without a Z
                # suffix) are ISO 8601, and fromisoformat parses all of them.
                datetime.fromisoformat(self.until)
            except ValueError as e:
                raise ValueError(
                    "Invalid 'until' date format. Use ISO format (YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS±HH:MM)"
                ) from e

        if self.frequency == "MONTHLY" and self.by_day and self.by_month_day:
            raise ValueError(
                "Cannot specify both 'by_day' and 'by_month_day' for monthly recurrence"
            )

        return self

    def _until_rrule_value(self) -> str:
        """The UNTIL value in RFC 5545 basic format: a bare date becomes
        YYYYMMDD, a datetime becomes UTC YYYYMMDDTHHMMSSZ when parseable."""
        if "T" not in self.until:
            try:
                return datetime.fromisoformat(self.until).strftime("%Y%m%d")
            except ValueError:
                return self.until.replace("-", "")

        try:
            parsed = datetime.fromisoformat(self.until)
        except ValueError:
            return self.until
        # An offset-aware value must shift to UTC before wearing a Z, or the
        # series' end moves; a naive value is already UTC wall-clock. Subtracting
        # the offset (not astimezone) keeps the result host-timezone independent.
        offset = parsed.utcoffset()
        if offset is not None:
            parsed -= offset
        return parsed.strftime("%Y%m%dT%H%M%SZ")

    def to_rrule_string(self) -> str:
        """Convert to an RFC 5545 RRULE string."""
        components = [f"FREQ={self.frequency}"]

        if self.interval != 1:
            components.append(f"INTERVAL={self.interval}")

        if self.count is not None:
            components.append(f"COUNT={self.count}")

        if self.until is not None:
            components.append(f"UNTIL={self._until_rrule_value()}")

        if self.by_day:
            components.append(f"BYDAY={','.join(self.by_day)}")

        if self.by_month_day:
            components.append(f"BYMONTHDAY={','.join(map(str, self.by_month_day))}")

        if self.by_month:
            components.append(f"BYMONTH={','.join(map(str, self.by_month))}")

        return "RRULE:" + ";".join(components)

    @field_validator("exclude_dates", "include_dates")
    @classmethod
    def validate_dates(cls, v: list[str] | None) -> list[str] | None:
        if v:
            date_pattern = re.compile(r"^\d{4}-\d{2}-\d{2}$")
            for date in v:
                if not date_pattern.match(date):
                    raise ValueError(f"Invalid date format: {date}. Use YYYY-MM-DD format.")
                try:
                    datetime.fromisoformat(date)
                except ValueError as e:
                    raise ValueError(f"Invalid date: {date}") from e
        return v

    model_config = ConfigDict(extra="forbid")


class RecurrenceData(BaseModel):
    """Complete recurrence data for an event."""

    rrule: RecurrenceRule = Field(..., title="Recurrence rule")

    def to_google_calendar_format(self) -> list[str]:
        """Convert to the format expected by the Google Calendar API."""
        rules = [self.rrule.to_rrule_string()]

        if self.rrule.include_dates:
            # Format: "RDATE;VALUE=DATE:20150609,20150714"
            formatted_dates = ",".join([date.replace("-", "") for date in self.rrule.include_dates])
            rules.append(f"RDATE;VALUE=DATE:{formatted_dates}")

        if self.rrule.exclude_dates:
            # Format: "EXDATE;VALUE=DATE:20150610,20150715"
            formatted_dates = ",".join([date.replace("-", "") for date in self.rrule.exclude_dates])
            rules.append(f"EXDATE;VALUE=DATE:{formatted_dates}")

        rules.reverse()  # Reverse to match Google Calendar's order
        return rules

    model_config = {"extra": "forbid"}


class EventUpdateRequest(WireModel):
    """Request to update one event's fields, identified by id and calendar."""

    event_id: str = Field(..., title="Event ID to update")
    calendar_id: str = Field(default="primary", title="Calendar ID containing the event")
    summary: str | None = Field(default=None, title="Updated event summary")
    description: str | None = Field(default=None, title="Updated event description")
    location: str | None = Field(default=None, title="Updated event location")
    start: str | None = Field(default=None, title="Updated start time in ISO 8601 format")
    end: str | None = Field(default=None, title="Updated end time in ISO 8601 format")
    is_all_day: bool | None = Field(default=None, title="Updated all-day status")
    timezone: ValidTimezone | None = Field(
        default=None, title="Timezone for the event (e.g., 'America/Los_Angeles', 'UTC')"
    )
    timezone_offset: ValidTimezone | None = Field(
        default=None, title="Updated timezone offset in (+|-)HH:MM format"
    )
    original_summary: str | None = Field(
        default=None, title="Original event summary for confirmation"
    )
    recurrence: RecurrenceData | None = Field(
        default=None, title="Recurrence rules for recurring event"
    )


class CalendarPreferencesDocument(OwnedDocument):
    """A user's calendar preferences: selected calendars and proactive-event behaviour. One per user."""

    selected_calendars: list[str] = Field(default_factory=list)
    #: Minutes before an event its prep run starts (the T-60 EXECUTE watch).
    prep_lead_minutes: int = Field(default=60, ge=1, le=1440)
    #: Minutes before an event its packet delivers (the T-10 watch).
    packet_lead_minutes: int = Field(default=10, ge=1, le=1440)
    #: Provider-confirmed own bookings from mail become calendar events without asking.
    auto_add_provider_bookings: bool = True
    #: All-day deadline events get a T-24h packet todo instead of being left alone.
    all_day_reminders: bool = True


class CalendarPreferencesUpdate(BaseModel):
    """Typed ``$set`` fields for calendar preferences."""

    model_config = ConfigDict(extra="forbid")

    selected_calendars: list[str] | None = None
    prep_lead_minutes: int | None = Field(default=None, ge=1, le=1440)
    packet_lead_minutes: int | None = Field(default=None, ge=1, le=1440)
    auto_add_provider_bookings: bool | None = None
    all_day_reminders: bool | None = None


class BaseCalendarEvent(BaseModel):
    """Base model for calendar events with common fields shared across models."""

    summary: str = Field(..., title="Event Summary")
    description: str = Field(default="", title="Event Description")
    location: str | None = Field(default=None, title="Event location")
    is_all_day: bool = Field(default=False, title="Is All Day Event")
    calendar_id: str | None = Field(default=None, title="Calendar ID")
    recurrence: RecurrenceData | None = Field(
        default=None, title="Recurrence rules for creating a recurring event"
    )
    attendees: list[str] | None = Field(
        default=None, title="List of attendee email addresses to invite"
    )
    create_meeting_room: bool = Field(
        default=False,
        title="If True, create a Google Meet video conference link for this event",
    )

    model_config = {"extra": "ignore"}


class EventCreateRequest(BaseCalendarEvent):
    """Model for calendar event creation for service layer."""

    # Optional on the wire: an all-day event may omit them (service picks
    # bounds); a timed event without them is rejected by the service, not the schema.
    start: str | None = Field(
        default=None, title="Start time in ISO format or date for all-day events"
    )
    end: str | None = Field(default=None, title="End time in ISO format or date for all-day events")
    timezone: ValidTimezone | None = Field(
        default=None, title="Timezone for the event (e.g., 'America/Los_Angeles', 'UTC')"
    )

    # Validate that start and end times are in ISO format or date format
    @field_validator("start", "end")
    @classmethod
    def validate_time_format(cls, v: str | None, info: ValidationInfo) -> str | None:
        if v is None:
            return None
        field_name = info.field_name

        try:
            datetime.fromisoformat(v)
        except ValueError:
            # strptime accepts unpadded YYYY-MM-DD that fromisoformat rejects; the
            # parsed value is a validity probe only, discarded after this check —
            # never treat it as UTC-aware.
            try:
                datetime.strptime(v, "%Y-%m-%d")  # noqa: DTZ007 -- validity probe, value discarded
            except ValueError as e:
                raise ValueError(
                    f"{field_name} must be in ISO format (YYYY-MM-DDTHH:MM:SS) or date format (YYYY-MM-DD)"
                ) from e

        return v

    @model_validator(mode="after")
    def validate_times(self) -> "EventCreateRequest":
        """Validate that start time is before end time for timed events."""
        if not self.is_all_day:
            try:
                start_time = datetime.fromisoformat(self.start)
                end_time = datetime.fromisoformat(self.end)

                if start_time >= end_time:
                    raise ValueError("Start time must be before end time")
            except ValueError as e:
                if "fromisoformat" not in str(e):
                    raise
                # This means the format validation failed, which is handled by the field validator

        return self


class BatchEventCreateRequest(BaseModel):
    """A batch of events to create in one call."""

    events: list[EventCreateRequest] = Field(..., title="List of events to create")


class BatchEventUpdateRequest(BaseModel):
    """A batch of events to update in one call."""

    events: list[EventUpdateRequest] = Field(..., title="List of events to update")


class SingleEventInput(BaseModel):
    """Single event definition for creation."""

    summary: str = Field(..., description="Title of the event")
    start_datetime: str = Field(
        ...,
        description="Start time in ISO format (e.g., '2024-01-15T10:00:00'). Use user's local time.",
    )
    end_datetime: str | None = Field(
        default=None,
        description=(
            "End time in ISO format, same style as start_datetime. "
            "Omit for a 30-minute event. For all-day events this is the last day (inclusive)."
        ),
    )
    calendar_id: str = Field(default="primary", description="Calendar ID")
    description: str | None = Field(default=None, description="Event description")
    location: str | None = Field(default=None, description="Event location")
    attendees: list[str] | None = Field(
        default=None, description="List of attendee email addresses"
    )
    is_all_day: bool = Field(default=False, description="All-day event")
    create_meeting_room: bool = Field(
        default=False,
        description="Whether to create a Google Meet video conference link for this event",
    )


class ConfirmProposalInput(BaseModel):
    """Input for confirming one mail-proposed calendar event by its proposal todo."""

    todo_id: str = Field(..., description="The proposed-event todo to confirm")


class CalendarBookingInput(BaseModel):
    """One event, booking, meeting or change the agent read out of a mail.

    The agent owns the reading and passes fields exactly as the mail says them;
    GAIA validates the dates, dedupes, checks policy and does the calendar work.
    """

    intent: BookingIntent = Field(
        default=BookingIntent.CREATE,
        description=(
            "create for a new event, booking or meeting the mail puts on the calendar; "
            "change or cancel for mail that moves, updates or cancels one the user already has"
        ),
    )
    kind: BookingKind = Field(
        default=BookingKind.OTHER,
        description=(
            "What it is: flight, hotel, rental_car, train, restaurant, ticket, appointment, "
            "deadline, meeting, ics_event, or booking for anything else"
        ),
    )
    summary: str = Field(
        min_length=1, max_length=200, description="Short title for the event, as the mail names it"
    )
    start: str | None = Field(
        default=None,
        description=(
            "Start as ISO 8601 with offset (2026-03-02T09:30:00+05:30), or YYYY-MM-DD for an "
            "all-day event. Required for create and change when the time moved."
        ),
    )
    end: str | None = Field(
        default=None,
        description="End in the same form; omit to use one hour (or one day for all-day)",
    )
    all_day: bool = Field(default=False, description="True for an all-day event")
    timezone: str | None = Field(
        default=None, description="IANA timezone (Asia/Kolkata) when start has no offset"
    )
    location: str | None = Field(
        default=None, description="Where it is or a join link, when the mail says"
    )
    organizer_email: str | None = Field(
        default=None, description="Who sent the invite or booking, when known"
    )
    confirmation_ref: str | None = Field(
        default=None,
        description="Booking/confirmation reference the mail names; required for change and cancel",
    )
    provider_confirmed: bool = Field(
        default=False,
        description=(
            "True only when the provider's own mail confirms the user's own booking; never for "
            "a person's meeting request or an invite from someone else"
        ),
    )
    thread_id: str | None = Field(
        default=None, description="The mail's thread id when known, so re-reads of it dedupe"
    )
    message_id: str | None = Field(default=None, description="The mail's message id when known")
    source: Literal["gmail", "ics"] = Field(
        default="gmail", description="gmail for a mail read by the agent, ics for an invite file"
    )


class ImportCalendarInviteInput(BaseModel):
    """Input for reading a mail's .ics invite attachment into proposed calendar events."""

    message_id: str = Field(..., description="The Gmail message id whose .ics file to import")


class CreateEventInput(BaseModel):
    """Input for creating one or more calendar events.

    Creation is immediate: under HIL the approval card is the confirmation,
    so there is no draft mode (removed — it split approval from execution
    across two ungated surfaces and confused models into double-confirming).
    """

    events: list[SingleEventInput] = Field(
        ...,
        description="List of events to create",
    )


class ListCalendarsInput(BaseModel):
    """Input for the list-calendars tool."""

    short: bool = Field(
        default=True,
        description="Return only essential fields (id, summary, description, backgroundColor)",
    )


class FetchEventsInput(BaseModel):
    """Input for fetching events from one or more calendars."""

    calendar_ids: list[str] | None = Field(
        default=None,
        description="Calendar IDs to fetch from. None or an empty list fetches from all the user's selected calendars. Use ['primary'] for just the primary calendar.",
    )
    time_min: str | None = Field(
        default=None,
        description="Start time filter (ISO format). Defaults to current time.",
    )
    time_max: str | None = Field(default=None, description="End time filter (ISO format)")
    max_results: int = Field(
        default=30, description="Maximum events to return (1-250)", ge=1, le=250
    )


class GetDaySummaryInput(BaseModel):
    """Input for getting a day's schedule summary."""

    date: str | None = Field(
        default=None,
        description="Date to get summary for (YYYY-MM-DD format). Defaults to today.",
    )


class FindEventInput(BaseModel):
    """Input for the find-event text-search tool."""

    query: str = Field(..., description="Search query text")
    calendar_id: str = Field(default="primary", description="Calendar ID to search")
    time_min: str | None = Field(default=None, description="Start time filter (ISO format)")
    time_max: str | None = Field(default=None, description="End time filter (ISO format)")


class EventReference(BaseModel):
    """Reference to a specific event by ID and calendar."""

    event_id: str = Field(..., description="Event ID")
    calendar_id: str = Field(default="primary", description="Calendar ID")


class GetEventInput(BaseModel):
    """Input for getting one or more events by ID."""

    events: list[EventReference] = Field(
        ...,
        description="List of events to get (each with event_id and calendar_id)",
    )


class DeleteEventInput(BaseModel):
    """Input for deleting one or more events."""

    events: list[EventReference] = Field(
        ...,
        description="List of events to delete (each with event_id and calendar_id)",
    )
    send_updates: str = Field(
        default="all",
        description="Notify attendees: 'all', 'externalOnly', 'none'",
    )


class PatchEventInput(BaseModel):
    """Input for the patch-event tool."""

    event_id: str = Field(..., description="Event ID to update")
    calendar_id: str = Field(default="primary", description="Calendar ID")
    summary: str | None = Field(default=None, description="New title")
    description: str | None = Field(default=None, description="New description")
    start_datetime: str | None = Field(default=None, description="New start time (ISO format)")
    end_datetime: str | None = Field(default=None, description="New end time (ISO format)")
    location: str | None = Field(default=None, description="New location")
    attendees: list[str] | None = Field(default=None, description="New attendees list")
    send_updates: str = Field(default="all", description="Notify attendees")


class AddRecurrenceInput(BaseModel):
    """Input for the add-recurrence tool."""

    event_id: str = Field(..., description="Event ID to add recurrence to")
    calendar_id: str = Field(default="primary", description="Calendar ID")
    frequency: Literal["DAILY", "WEEKLY", "MONTHLY", "YEARLY"] = Field(
        ..., description="Recurrence frequency"
    )
    interval: int = Field(default=1, description="Interval between occurrences", ge=1)
    count: int = Field(default=0, description="Number of occurrences (don't use with until_date)")
    until_date: str = Field(
        default="",
        description="End date for recurrence (YYYY-MM-DD) (don't use with count)",
    )
    by_day: list[str] = Field(
        default_factory=list,
        description="Days of week: 'SU', 'MO', 'TU', 'WE', 'TH', 'FR', 'SA'",
    )

    @field_validator("by_day")
    @classmethod
    def validate_by_day(cls, v: list[str]) -> list[str]:
        if v:
            valid_days = {"SU", "MO", "TU", "WE", "TH", "FR", "SA"}
            for day in v:
                if day not in valid_days:
                    raise ValueError(f"Invalid day: {day}. Must be one of {valid_days}")
        return v

    @model_validator(mode="after")
    def validate_recurrence(self) -> "AddRecurrenceInput":
        if self.count > 0 and self.until_date:
            raise ValueError("Cannot specify both 'count' and 'until_date'")
        return self


class EventToolFailure(BaseModel):
    """One event a get/delete tool could not act on, keyed like its ``EventReference``."""

    event_id: str
    calendar_id: str
    error: str


class FetchedEvent(BaseModel):
    """One event the get-event tool fetched, alongside the reference that asked for it."""

    event_id: str
    calendar_id: str
    event: GoogleCalendarEventResource


class EventDraftFailure(BaseModel):
    """One event of a create batch rejected before any Google call."""

    index: int
    summary: str
    error: str


class CreatedEventSummary(BaseModel):
    """What the create-event tool reports for an event Google accepted."""

    index: int
    summary: str
    event_id: str | None
    calendar_id: str
    link: str | None
    start: GoogleCalendarEventDateTime
    end: GoogleCalendarEventDateTime
