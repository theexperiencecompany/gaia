from datetime import datetime
from enum import StrEnum
import re
from typing import Literal, NotRequired, TypedDict, cast, override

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

from app.models.document_models import OwnedDocument
from app.models.wire_models import WireModel
from app.schemas.common import ResponseModel
from app.utils.timezone import ValidTimezone

CALENDAR_ID_DESCRIPTION = "Calendar ID"


class CalendarPreferencesUpdateRequest(BaseModel):
    """Request to replace the user's selected-calendar preference set."""

    selected_calendars: list[str]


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
    @override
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

    @property
    def answer(self) -> CalendarResponse | None:
        """Return how they answered the invitation; None for a status Google never documented."""
        return _GOOGLE_RESPONSES.get(self.responseStatus or "")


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
    eventType: str | None = None
    start: GoogleCalendarEventDateTime | None = None
    end: GoogleCalendarEventDateTime | None = None
    recurrence: list[str] | None = None
    htmlLink: str | None = None
    hangoutLink: str | None = None
    #: The series an event is one day of.
    recurringEventId: str | None = None
    #: "transparent" leaves the owner's time free.
    transparency: str | None = None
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
    def takes_time(self) -> bool:
        """Whether the owner's time is taken by it: neither declined nor shown as free."""
        return not self.declined_by_user and self.transparency != "transparent"

    @property
    def response(self) -> CalendarResponse:
        """Return how the owner answered: their attendee row's status; their own event when they organize it or none is theirs."""
        if self.organizer is not None and self.organizer.is_self:
            return CalendarResponse.OWN
        mine = next((a for a in self.attendees or [] if a.is_self), None)
        return (mine.answer if mine is not None else None) or CalendarResponse.OWN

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


class GoogleCalendarEventStanding(BaseModel):
    """Whether an event still stands: Google keeps a cancelled one readable for a while."""

    status: str | None = None

    @property
    def is_cancelled(self) -> bool:
        return self.status == "cancelled"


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


class CalendarEventRead(TypedDict):
    """One event as a calendar read tells the agent of it: enough to answer about it and to act on it.

    What an event has nothing to say about is left out, so a plain block of time costs a few words.
    """

    id: str
    calendar_id: str
    calendar_name: str
    summary: str
    start_time: str
    end_time: str
    location: NotRequired[str]
    #: How the user answered an invitation; an event of their own has none.
    your_answer: NotRequired[CalendarResponse]
    organizer: NotRequired[str]
    #: Each guest but the user, as "Name <email>: answer".
    guests: NotRequired[list[str]]
    video_link: NotRequired[str]
    notes: NotRequired[str]
    repeats: NotRequired[bool]
    leaves_time_free: NotRequired[bool]


class FreeTime(TypedDict):
    """One stretch of time nothing in the user's calendars takes."""

    start: str
    end: str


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

    def _until_rrule_value(self, until: str) -> str:
        """The UNTIL value in RFC 5545 basic format: a bare date becomes
        YYYYMMDD, a datetime becomes UTC YYYYMMDDTHHMMSSZ when parseable."""
        if "T" not in until:
            try:
                return datetime.fromisoformat(until).strftime("%Y%m%d")
            except ValueError:
                return until.replace("-", "")

        try:
            parsed = datetime.fromisoformat(until)
        except ValueError:
            return until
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
            components.append(f"UNTIL={self._until_rrule_value(self.until)}")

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
    """A user's calendar preferences: the ids of the calendars they have selected. One per user."""

    selected_calendars: list[str] = Field(default_factory=list)


class CalendarPreferencesUpdate(BaseModel):
    """Typed fields to set on calendar preferences."""

    model_config = ConfigDict(extra="forbid")

    selected_calendars: list[str] | None = None


class BaseCalendarEvent(BaseModel):
    """Base model for calendar events with common fields shared across models."""

    summary: str = Field(..., title="Event Summary")
    description: str = Field(default="", title="Event Description")
    is_all_day: bool = Field(default=False, title="Is All Day Event")
    calendar_id: str | None = Field(default=None, title=CALENDAR_ID_DESCRIPTION)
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

    # Only an all-day event may omit them: the service picks its bounds.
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
            if self.start is None or self.end is None:
                raise ValueError("A timed event needs a start and an end")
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
    calendar_id: str = Field(default="primary", description=CALENDAR_ID_DESCRIPTION)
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
        description=(
            "Leave out to read all the user's selected calendars. Name calendar IDs only when the "
            "user asked for one calendar: the event they mean may be on any of them."
        ),
    )
    time_min: str | None = Field(
        default=None,
        description="Start time filter (ISO format). Defaults to current time.",
    )
    time_max: str | None = Field(default=None, description="End time filter (ISO format)")
    max_results: int = Field(
        default=30, description="Maximum events to return (1-250)", ge=1, le=250
    )


class FindFreeTimeInput(BaseModel):
    """Input for finding when the user is free."""

    time_min: str = Field(..., description="Start of the time to look in (ISO format)")
    time_max: str = Field(..., description="End of the time to look in (ISO format)")
    minutes: int = Field(default=30, description="The shortest free stretch to return", ge=1)


class GetDaySummaryInput(BaseModel):
    """Input for getting a day's schedule summary."""

    date: str | None = Field(
        default=None,
        description="Date to get summary for (YYYY-MM-DD format). Defaults to today.",
    )


class FindEventInput(BaseModel):
    """Input for the find-event text-search tool."""

    query: str = Field(..., description="Search query text")
    time_min: str | None = Field(default=None, description="Start time filter (ISO format)")
    time_max: str | None = Field(default=None, description="End time filter (ISO format)")


class EventReference(BaseModel):
    """Reference to a specific event by ID and calendar."""

    event_id: str = Field(..., description="Event ID")
    calendar_id: str = Field(default="primary", description=CALENDAR_ID_DESCRIPTION)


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
    calendar_id: str = Field(default="primary", description=CALENDAR_ID_DESCRIPTION)
    summary: str | None = Field(default=None, description="New title")
    description: str | None = Field(default=None, description="New description")
    start_datetime: str | None = Field(
        default=None,
        description=(
            "New start time (ISO format), or a date for an all-day event. Alone, it moves the "
            "event and keeps its length; an all-day event given a time becomes 30 minutes."
        ),
    )
    end_datetime: str | None = Field(
        default=None,
        description="New end time (ISO format), or the last day (inclusive) of an all-day event",
    )
    location: str | None = Field(default=None, description="New location")
    attendees: list[str] | None = Field(
        default=None,
        description=(
            "Every guest's email after the change, the ones already invited included: a guest "
            "left out is uninvited, and one who stays keeps their answer."
        ),
    )
    send_updates: str = Field(default="all", description="Notify attendees")


class AddRecurrenceInput(BaseModel):
    """Input for the add-recurrence tool."""

    event_id: str = Field(..., description="Event ID to add recurrence to")
    calendar_id: str = Field(default="primary", description=CALENDAR_ID_DESCRIPTION)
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
