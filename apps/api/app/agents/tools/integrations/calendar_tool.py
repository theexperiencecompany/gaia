"""Calendar tools using Composio custom tool infrastructure.

These tools provide calendar functionality routed through Composio's proxy.
The proxy attaches the user's OAuth token server-side, so tools only need to
look up `user_id` from `auth_credentials`.

Note: Errors raised here propagate as exceptions; Composio wraps responses
in {successful, data, error} format automatically.
"""

import asyncio
from collections.abc import Callable, Coroutine, Sequence
from concurrent.futures import ThreadPoolExecutor
import contextvars
from datetime import UTC, date, datetime, timedelta, tzinfo
from http import HTTPStatus
from typing import TypeVar, cast

from composio.types import ExecuteRequestFn
from langgraph.config import get_config
from pydantic import TypeAdapter

from app.constants.calendar import DEFAULT_CALENDAR_COLOR, DEFAULT_EVENT_DURATION
from app.constants.log_tags import LogTag
from app.db.repositories.users import user_repository
from app.decorators import with_doc
from app.models.agent_config import home_timezone_from_config
from app.models.agent_models import current_stream_writer, read_agent_configurable
from app.models.calendar_models import (
    AddRecurrenceInput,
    CalendarEventDisplay,
    CalendarEventRead,
    CalendarEventsResponse,
    CalendarListCard,
    CalendarSummary,
    CreatedEventSummary,
    CreateEventInput,
    DeleteEventInput,
    EventDraftFailure,
    EventReference,
    EventToolFailure,
    FetchedEvent,
    FetchEventsInput,
    FindEventInput,
    FindFreeTimeInput,
    GetDaySummaryInput,
    GetEventInput,
    GoogleCalendarAttendee,
    GoogleCalendarEventDateTime,
    GoogleCalendarEventResource,
    GoogleCalendarEventWrite,
    GoogleConferenceCreateRequest,
    GoogleConferenceData,
    GoogleConferenceSolutionKey,
    ListCalendarsInput,
    PatchEventInput,
    SingleEventInput,
)
from app.models.common_models import GatherContextInput
from app.models.integrations.composio import CustomToolAuthCredentials
from app.models.tool_card_registry import tool_card
from app.services import calendar_service
from app.services.calendar_events import (
    busy_hours,
    free_time,
    guest_list,
    moved_bounds,
    read_event,
)
from app.services.composio.langchain_composio_service import ComposioClient
from app.services.composio.proxy_client import ProxyRequest, proxy_request_sync
from app.templates.docstrings.calendar_tool_docs import (
    CUSTOM_ADD_RECURRENCE as CUSTOM_ADD_RECURRENCE_DOC,
    CUSTOM_CREATE_EVENT as CUSTOM_CREATE_EVENT_DOC,
    CUSTOM_DELETE_EVENT as CUSTOM_DELETE_EVENT_DOC,
    CUSTOM_FETCH_EVENTS as CUSTOM_FETCH_EVENTS_DOC,
    CUSTOM_FIND_EVENT as CUSTOM_FIND_EVENT_DOC,
    CUSTOM_FIND_FREE_TIME as CUSTOM_FIND_FREE_TIME_DOC,
    CUSTOM_GET_DAY_SUMMARY as CUSTOM_GET_DAY_SUMMARY_DOC,
    CUSTOM_GET_EVENT as CUSTOM_GET_EVENT_DOC,
    CUSTOM_LIST_CALENDARS as CUSTOM_LIST_CALENDARS_DOC,
    CUSTOM_PATCH_EVENT as CUSTOM_PATCH_EVENT_DOC,
)
from app.utils.calendar_utils import calendar_events_endpoint
from app.utils.concurrency import ContextThreadPoolExecutor, run_on_captured_loop
from app.utils.context_utils import execute_tool
from app.utils.errors import AppError
from app.utils.timezone import Timezone
from shared.py.wide_events import log

CALENDAR_TOOLKIT = "GOOGLECALENDAR"

_T = TypeVar("_T")

#: Provider statuses for an event that does not exist: 404 for an unknown id, 410 for a deleted one.
_GONE_STATUSES: frozenset[int] = frozenset({HTTPStatus.NOT_FOUND, HTTPStatus.GONE})


def _run_sync(coro: Coroutine[object, object, _T], *, timeout: float | None = None) -> _T:
    """Run an async service call from a synchronous Composio custom-tool body.

    The custom tools call async services (calendar_service, user_service) that
    drive the loop-bound async database engine. In production the tool runs on a worker
    thread with no running loop of its own, so the coroutine is dispatched onto
    the server loop the client was built on — ``asyncio.run`` there would spin a
    fresh loop and make the engine raise "attached to a different loop". When the tool
    is already inside a running loop (nested-loop test harnesses), that loop can't
    be blocked, so the coroutine is offloaded to a fresh thread + loop.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return run_on_captured_loop(coro, timeout=timeout)
    pool = ContextThreadPoolExecutor(max_workers=1)  # pragma: no mutate — one task
    try:
        return pool.submit(lambda: asyncio.run(coro)).result(timeout=timeout)
    finally:
        # wait=False, so no `with` block: shutting the pool down with wait=True
        # joins the worker, which would make `timeout` a no-op — the caller would
        # still block for however long the coroutine takes.
        pool.shutdown(wait=False)


def _write_event(request: ProxyRequest) -> object:
    """Send one write to Google Calendar, then tell the user's open clients their events changed."""
    response = proxy_request_sync(request)
    _run_sync(calendar_service.announce_calendar_changed(request.user_id))
    return response


def _warn_metadata_unavailable(user_id: str, error: Exception) -> None:
    """Record that an event card goes out without calendar names and colors, and why."""
    log.warning(
        f"{LogTag.TOOL} Calendar metadata unavailable, events shown without calendar names",
        user_id=user_id,
        error_type=type(error).__name__,
        error=str(error),
    )


def _shown_and_read(
    user_id: str, events: list[GoogleCalendarEventResource]
) -> tuple[list[CalendarEventDisplay], list[CalendarEventRead]]:
    """Return the events as the user's card shows them and as the agent reads them.

    Without calendar names and colors both still render, unnamed.
    """
    try:
        color_map, name_map = _run_sync(calendar_service.get_calendar_metadata_map(user_id))
    except Exception as e:
        _warn_metadata_unavailable(user_id, e)
        color_map, name_map = {}, {}
    cards = [calendar_service.format_event_for_frontend(e, color_map, name_map) for e in events]
    return cards, [read_event(event, name_map) for event in events]


def _next_attended(
    events: list[GoogleCalendarEventResource], reads: list[CalendarEventRead], now: datetime
) -> CalendarEventRead | None:
    """Return the first event still to come that takes the user's time, as the agent reads it."""
    for event, read in zip(events, reads, strict=True):
        starts = event.start.dateTime if event.start else None
        if starts and event.takes_time and datetime.fromisoformat(starts) > now:
            return read
    return None


def _unread(result: CalendarEventsResponse, *, whole: bool = False) -> dict[str, object]:
    """Name the calendars that did not answer, so their silence is not read as an empty day.

    whole: the answer needs every event, so a calendar read only in part counts too.
    """
    missed = [*result.calendars_failed, *(result.calendars_truncated if whole else [])]
    return {"calendars_not_read": missed} if missed else {}


def _extract_datetime(dt: GoogleCalendarEventDateTime) -> str:
    """Return the timed dateTime of a Google start/end, else its all-day date."""
    return dt.dateTime or dt.date or ""


def _calendar_card(cal: CalendarSummary) -> CalendarListCard:
    """The calendar list card's row for one calendar."""
    return CalendarListCard(
        name=cal.summary,
        id=cal.id,
        description=cal.description,
        backgroundColor=cal.backgroundColor,
    )


def _run_config_home_timezone() -> tzinfo | None:
    try:
        config = get_config()
        if read_agent_configurable(config).user_timezone:
            return home_timezone_from_config(config).tzinfo
    except Exception:
        log.error(f"{LogTag.TOOL} Error getting user timezone")
    return None


def _parse_event_datetimes(event: SingleEventInput) -> tuple[datetime, datetime | None]:
    """ISO start/end datetimes; raises ValueError with a user-facing message on bad input."""
    try:
        start_dt = datetime.fromisoformat(event.start_datetime)
    except ValueError as e:
        raise ValueError(f"Invalid start_datetime format: {e}") from e

    end_dt: datetime | None = None
    if event.end_datetime:
        try:
            end_dt = datetime.fromisoformat(event.end_datetime)
        except ValueError as e:
            raise ValueError(f"Invalid end_datetime format: {e}") from e
    return start_dt, end_dt


def _all_day_bounds(
    start_dt: datetime, end_dt: datetime | None
) -> tuple[GoogleCalendarEventDateTime, GoogleCalendarEventDateTime]:
    """All-day Google start/end dates; the end date is exclusive, so the inclusive last day becomes the following date."""
    last_day = end_dt or start_dt
    return (
        GoogleCalendarEventDateTime(date=start_dt.strftime("%Y-%m-%d")),
        GoogleCalendarEventDateTime(date=(last_day + timedelta(days=1)).strftime("%Y-%m-%d")),
    )


def _home_zone_for(field: str) -> tzinfo:
    """Return the zone a time without an offset is read in; raises ValueError naming field when none is known."""
    user_tz = _run_config_home_timezone()
    if user_tz is None:
        # Google 400s a naked wall time, and that failure used to land after
        # the user approved. Fail fast so the model adds an explicit offset.
        raise ValueError(
            f"{field} has no UTC offset and no home timezone is "
            "configured: pass an explicit offset (e.g. 2026-09-21T11:00:00+05:30)."
        )
    return user_tz


def _with_offset(value: str, field: str) -> str:
    """Return an ISO time that names its offset; a wall time without one is the user's own."""
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as e:
        raise ValueError(f"Invalid {field} format: {e}") from e
    if moment.tzinfo is not None:
        return value
    return moment.replace(tzinfo=_home_zone_for(field)).isoformat()


def _new_bound(
    value: str | None, field: str, *, last_day: bool = False
) -> GoogleCalendarEventDateTime | None:
    """Return the start or end a changed time names; a bare date is a whole day, and Google's end is the day after."""
    if value is None:
        return None
    try:
        day = date.fromisoformat(value)
    except ValueError:
        return GoogleCalendarEventDateTime(dateTime=_with_offset(value, field))
    return GoogleCalendarEventDateTime(date=(day + timedelta(days=int(last_day))).isoformat())


def _stamp_user_timezone(start_dt: datetime, end_dt: datetime) -> tuple[datetime, datetime]:
    """Stamp naive datetimes with the user's home zone; raises ValueError when no zone is known."""
    if start_dt.tzinfo is not None and end_dt.tzinfo is not None:
        return start_dt, end_dt
    user_tz = _home_zone_for("start_datetime")
    if start_dt.tzinfo is None:
        start_dt = start_dt.replace(tzinfo=user_tz)
    if end_dt.tzinfo is None:
        end_dt = end_dt.replace(tzinfo=user_tz)
    return start_dt, end_dt


_BATCH_CONCURRENCY = 10
_ItemT = TypeVar("_ItemT")
_OutT = TypeVar("_OutT")


def _map_concurrent(
    items: Sequence[_ItemT],
    worker: Callable[[_ItemT], _OutT],
    *,
    max_workers: int = _BATCH_CONCURRENCY,
) -> list[_OutT]:
    """Run worker across items concurrently when there are 2+, preserving input order and contextvars."""
    if len(items) <= 1:
        return [worker(item) for item in items]
    with ThreadPoolExecutor(max_workers=min(len(items), max_workers)) as pool:
        futures = [pool.submit(contextvars.copy_context().run, worker, item) for item in items]
        return [future.result() for future in futures]


def _resolve_event_bounds(
    event: SingleEventInput,
) -> tuple[GoogleCalendarEventDateTime, GoogleCalendarEventDateTime]:
    """Google start/end for one event; raises ValueError with a user-facing message on bad input."""
    start_dt, end_dt = _parse_event_datetimes(event)

    # Google treats an all-day end.date as exclusive, so an inclusive last
    # day (or a missing end) becomes the following date.
    if event.is_all_day:
        return _all_day_bounds(start_dt, end_dt)

    if end_dt is None:
        end_dt = start_dt + DEFAULT_EVENT_DURATION
    start_dt, end_dt = _stamp_user_timezone(start_dt, end_dt)

    if end_dt <= start_dt:
        raise ValueError("end_datetime must be after start_datetime.")

    return (
        GoogleCalendarEventDateTime(dateTime=start_dt.isoformat()),
        GoogleCalendarEventDateTime(dateTime=end_dt.isoformat()),
    )


def register_calendar_custom_tools(composio: ComposioClient) -> list[str]:
    """Register calendar tools as Composio custom tools."""

    @composio.tools.custom_tool(toolkit="GOOGLECALENDAR")
    @with_doc(CUSTOM_LIST_CALENDARS_DOC)
    def CUSTOM_LIST_CALENDARS(
        request: ListCalendarsInput,
        execute_request: ExecuteRequestFn,
        auth_credentials: dict[str, object],
    ) -> dict[str, object]:
        del execute_request  # unused: framework-mandated custom-tool signature
        log.set(tool={"integration": "google_calendar", "action": "list_calendars"})
        user_id = CustomToolAuthCredentials.parse(auth_credentials).user_id
        calendar_list = _run_sync(calendar_service.list_calendars(user_id))
        summaries = calendar_service.to_calendar_summaries(calendar_list)
        calendars = (
            [summary.model_dump() for summary in summaries]
            if request.short
            else [entry.model_dump() for entry in calendar_list.items]
        )

        if summaries:
            current_stream_writer()(
                tool_card(
                    "calendar_list_fetch_data", [_calendar_card(summary) for summary in summaries]
                )
            )

        return {"calendars": calendars}

    @composio.tools.custom_tool(toolkit="GOOGLECALENDAR")
    @with_doc(CUSTOM_GET_DAY_SUMMARY_DOC)
    def CUSTOM_GET_DAY_SUMMARY(
        request: GetDaySummaryInput,
        execute_request: ExecuteRequestFn,
        auth_credentials: dict[str, object],
    ) -> dict[str, object]:
        del execute_request  # unused: framework-mandated custom-tool signature
        log.set(tool={"integration": "google_calendar", "action": "get_day_summary"})
        user_id = CustomToolAuthCredentials.parse(auth_credentials).user_id

        try:
            user = _run_sync(user_repository.get(user_id), timeout=5)
            user_timezone = user.timezone if user else None
        except Exception as e:
            log.warning(
                f"{LogTag.TOOL} Could not load user for day summary timezone, using UTC",
                user_id=user_id,
                error_type=type(e).__name__,
            )
            user_timezone = None

        # Offset-safe (a stored ±HH:MM home zone makes zoneinfo.ZoneInfo raise); None is UTC.
        home_tz = Timezone.parse_strict(user_timezone)
        tz = home_tz.tzinfo
        user_timezone = home_tz.value

        now = datetime.now(tz)
        if request.date:
            try:
                target_date = datetime.strptime(request.date, "%Y-%m-%d").replace(tzinfo=tz)
            except ValueError as e:
                raise ValueError(f"Invalid date format: {request.date}. Use YYYY-MM-DD.") from e
        else:
            target_date = now

        day_start = target_date.replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = day_start + timedelta(days=1)

        result = _run_sync(
            calendar_service.get_calendar_events(
                user_id=user_id,
                selected_calendars=None,
                time_min=day_start.isoformat(),
                time_max=day_end.isoformat(),
                max_results=100,
            )
        )

        cards, reads = _shown_and_read(user_id, result.events)
        result_data: dict[str, object] = {
            "date": day_start.strftime("%Y-%m-%d"),
            "timezone": user_timezone,
            "events": reads,
            "next_event": (
                _next_attended(result.events, reads, now)
                if day_start.date() == now.date()
                else None
            ),
            "busy_hours": busy_hours(result.events),
            **_unread(result),
        }

        if cards:
            current_stream_writer()(tool_card("calendar_fetch_data", cards))

        return result_data

    @composio.tools.custom_tool(toolkit="GOOGLECALENDAR")
    @with_doc(CUSTOM_FETCH_EVENTS_DOC)
    def CUSTOM_FETCH_EVENTS(
        request: FetchEventsInput,
        execute_request: ExecuteRequestFn,
        auth_credentials: dict[str, object],
    ) -> dict[str, object]:
        del execute_request  # unused: framework-mandated custom-tool signature
        log.set(tool={"integration": "google_calendar", "action": "fetch_events"})
        user_id = CustomToolAuthCredentials.parse(auth_credentials).user_id

        time_min = (
            _with_offset(request.time_min, "time_min")
            if request.time_min
            else datetime.now(UTC).isoformat()
        )

        result = _run_sync(
            calendar_service.get_calendar_events(
                user_id=user_id,
                selected_calendars=request.calendar_ids or None,
                time_min=time_min,
                time_max=_with_offset(request.time_max, "time_max") if request.time_max else None,
                max_results=request.max_results,
            )
        )

        cards, reads = _shown_and_read(user_id, result.events)
        if cards:
            current_stream_writer()(tool_card("calendar_fetch_data", cards))

        return {"events": reads, "has_more": result.has_more, **_unread(result)}

    @composio.tools.custom_tool(toolkit="GOOGLECALENDAR")
    @with_doc(CUSTOM_FIND_FREE_TIME_DOC)
    def CUSTOM_FIND_FREE_TIME(
        request: FindFreeTimeInput,
        execute_request: ExecuteRequestFn,
        auth_credentials: dict[str, object],
    ) -> dict[str, object]:
        del execute_request  # unused: framework-mandated custom-tool signature
        log.set(tool={"integration": "google_calendar", "action": "find_free_time"})
        user_id = CustomToolAuthCredentials.parse(auth_credentials).user_id
        time_min = _with_offset(request.time_min, "time_min")
        time_max = _with_offset(request.time_max, "time_max")
        start = datetime.fromisoformat(time_min)
        start = start.astimezone(_run_config_home_timezone() or start.tzinfo)

        result = _run_sync(
            calendar_service.get_calendar_events(
                user_id=user_id, time_min=time_min, time_max=time_max, fetch_all=True
            )
        )
        attended = [event for event in result.events if event.takes_time]
        return {
            "free": free_time(
                attended,
                start,
                datetime.fromisoformat(time_max),
                timedelta(minutes=request.minutes),
            ),
            "taken_by": _shown_and_read(user_id, attended)[1],
            **_unread(result, whole=True),
        }

    @composio.tools.custom_tool(toolkit="GOOGLECALENDAR")
    @with_doc(CUSTOM_FIND_EVENT_DOC)
    def CUSTOM_FIND_EVENT(
        request: FindEventInput,
        execute_request: ExecuteRequestFn,
        auth_credentials: dict[str, object],
    ) -> dict[str, object]:
        del execute_request  # unused: framework-mandated custom-tool signature
        log.set(tool={"integration": "google_calendar", "action": "find_event"})
        user_id = CustomToolAuthCredentials.parse(auth_credentials).user_id

        result = _run_sync(
            calendar_service.search_calendar_events_native(
                query=request.query,
                user_id=user_id,
                time_min=_with_offset(request.time_min, "time_min") if request.time_min else None,
                time_max=_with_offset(request.time_max, "time_max") if request.time_max else None,
            )
        )

        cards, reads = _shown_and_read(user_id, result.matching_events)
        if cards:
            current_stream_writer()(tool_card("calendar_fetch_data", cards))

        return {"events": reads}

    @composio.tools.custom_tool(toolkit="GOOGLECALENDAR")
    @with_doc(CUSTOM_GET_EVENT_DOC)
    def CUSTOM_GET_EVENT(
        request: GetEventInput,
        execute_request: ExecuteRequestFn,
        auth_credentials: dict[str, object],
    ) -> dict[str, object]:
        del execute_request  # unused: framework-mandated custom-tool signature
        log.set(tool={"integration": "google_calendar", "action": "get_event"})
        user_id = CustomToolAuthCredentials.parse(auth_credentials).user_id

        results: list[FetchedEvent] = []
        not_found: list[EventReference] = []
        errors: list[EventToolFailure] = []

        def _get_one(
            event_ref: EventReference,
        ) -> tuple[FetchedEvent | None, EventReference | None, EventToolFailure | None]:
            try:
                event = GoogleCalendarEventResource.model_validate(
                    proxy_request_sync(
                        ProxyRequest(
                            user_id=user_id,
                            toolkit=CALENDAR_TOOLKIT,
                            endpoint=calendar_events_endpoint(
                                event_ref.calendar_id, event_ref.event_id
                            ),
                            method="GET",
                        )
                    )
                )
                return (
                    FetchedEvent(
                        event_id=event_ref.event_id,
                        calendar_id=event_ref.calendar_id,
                        event=event,
                    ),
                    None,
                    None,
                )
            except AppError as e:
                # A deleted event (or a stale recurring-instance id) is an answer, not a failure.
                if e.status_code in _GONE_STATUSES:
                    return None, event_ref, None
                log.error(
                    f"{LogTag.TOOL} Error getting event",
                    event_id=event_ref.event_id,
                    error_type=type(e).__name__,
                    status_code=e.status_code,
                )
                return (
                    None,
                    None,
                    EventToolFailure(
                        event_id=event_ref.event_id,
                        calendar_id=event_ref.calendar_id,
                        error=f"Failed to get: {e.message}",
                    ),
                )

        for fetched, missing, failure in _map_concurrent(request.events, _get_one):
            if fetched is not None:
                results.append(fetched)
            if missing is not None:
                not_found.append(missing)
            if failure is not None:
                errors.append(failure)

        log.set_ns("tool", fetched=len(results), not_found=len(not_found), failed=len(errors))
        # JSON-native fields: python and json dumps are identical
        failures = [error.model_dump(mode="json") for error in errors]  # pragma: no mutate
        if errors and not (results or not_found):
            raise RuntimeError(f"Failed to get events: {failures}")

        # `errors` must travel with the partial result — dropping it made the
        # agent report a batch where some events failed as a clean success.
        return {
            # JSON-native fields: python and json dumps are identical
            "events": [result.model_dump(mode="json") for result in results],  # pragma: no mutate
            "not_found": [ref.model_dump(mode="json") for ref in not_found],  # pragma: no mutate
            "errors": failures,
        }

    @composio.tools.custom_tool(toolkit="GOOGLECALENDAR")
    @with_doc(CUSTOM_DELETE_EVENT_DOC)
    def CUSTOM_DELETE_EVENT(
        request: DeleteEventInput,
        execute_request: ExecuteRequestFn,
        auth_credentials: dict[str, object],
    ) -> dict[str, object]:
        del execute_request  # unused: framework-mandated custom-tool signature
        log.set(tool={"integration": "google_calendar", "action": "delete_event"})
        user_id = CustomToolAuthCredentials.parse(auth_credentials).user_id

        deleted: list[EventReference] = []
        not_found: list[EventReference] = []
        errors: list[EventToolFailure] = []

        def _delete_one(
            event_ref: EventReference,
        ) -> tuple[EventReference | None, EventReference | None, EventToolFailure | None]:
            try:
                _write_event(
                    ProxyRequest(
                        user_id=user_id,
                        toolkit=CALENDAR_TOOLKIT,
                        endpoint=calendar_events_endpoint(
                            event_ref.calendar_id, event_ref.event_id
                        ),
                        method="DELETE",
                        query={"sendUpdates": request.send_updates},
                    )
                )
                return event_ref, None, None
            except AppError as e:
                if e.status_code in _GONE_STATUSES:
                    return None, event_ref, None
                log.error(
                    f"{LogTag.TOOL} Error deleting event",
                    event_id=event_ref.event_id,
                    error_type=type(e).__name__,
                    status_code=e.status_code,
                )
                return (
                    None,
                    None,
                    EventToolFailure(
                        event_id=event_ref.event_id,
                        calendar_id=event_ref.calendar_id,
                        error=f"Failed to delete: {e.message}",
                    ),
                )

        for ok_ref, missing_ref, failure in _map_concurrent(request.events, _delete_one):
            if ok_ref is not None:
                deleted.append(ok_ref)
            if missing_ref is not None:
                not_found.append(missing_ref)
            if failure is not None:
                errors.append(failure)

        # JSON-native fields: python and json dumps are identical
        failures = [error.model_dump(mode="json") for error in errors]  # pragma: no mutate
        if errors and not (deleted or not_found):
            raise RuntimeError(f"Failed to delete events: {failures}")

        # JSON-native fields: python and json dumps are identical
        deleted_refs = [ref.model_dump(mode="json") for ref in deleted]  # pragma: no mutate
        return {
            "deleted": deleted_refs,
            "not_found": [ref.model_dump(mode="json") for ref in not_found],  # pragma: no mutate
            "errors": failures,
        }

    @composio.tools.custom_tool(toolkit="GOOGLECALENDAR")
    @with_doc(CUSTOM_PATCH_EVENT_DOC)
    def CUSTOM_PATCH_EVENT(
        request: PatchEventInput,
        execute_request: ExecuteRequestFn,
        auth_credentials: dict[str, object],
    ) -> dict[str, object]:
        del execute_request  # unused: framework-mandated custom-tool signature
        log.set(tool={"integration": "google_calendar", "action": "patch_event"})
        user_id = CustomToolAuthCredentials.parse(auth_credentials).user_id

        endpoint = calendar_events_endpoint(request.calendar_id, request.event_id)
        write = GoogleCalendarEventWrite(
            summary=request.summary, description=request.description, location=request.location
        )
        # JSON-native fields: python and json dumps are identical
        dumped = write.model_dump(mode="json", exclude_none=True)  # pragma: no mutate
        body = cast("dict[str, object]", dumped)
        start = _new_bound(request.start_datetime, "start_datetime")
        end = _new_bound(request.end_datetime, "end_datetime", last_day=True)
        if start or end or request.attendees:
            stored = GoogleCalendarEventResource.model_validate(
                proxy_request_sync(
                    ProxyRequest(
                        user_id=user_id, toolkit=CALENDAR_TOOLKIT, endpoint=endpoint, method="GET"
                    )
                )
            )
            body |= moved_bounds(stored, start, end)
            if request.attendees:
                body["attendees"] = guest_list(stored, request.attendees)
        if request.attendees == []:
            body["attendees"] = []

        event = GoogleCalendarEventResource.model_validate(
            _write_event(
                ProxyRequest(
                    user_id=user_id,
                    toolkit=CALENDAR_TOOLKIT,
                    endpoint=endpoint,
                    method="PATCH",
                    body=body,
                    query={"sendUpdates": request.send_updates},
                )
            )
        )

        # JSON-native fields: python and json dumps are identical
        return {"event": event.model_dump(mode="json")}  # pragma: no mutate

    @composio.tools.custom_tool(toolkit="GOOGLECALENDAR")
    @with_doc(CUSTOM_ADD_RECURRENCE_DOC)
    def CUSTOM_ADD_RECURRENCE(
        request: AddRecurrenceInput,
        execute_request: ExecuteRequestFn,
        auth_credentials: dict[str, object],
    ) -> dict[str, object]:
        del execute_request  # unused: framework-mandated custom-tool signature
        log.set(tool={"integration": "google_calendar", "action": "add_recurrence"})
        user_id = CustomToolAuthCredentials.parse(auth_credentials).user_id
        endpoint = calendar_events_endpoint(request.calendar_id, request.event_id)

        event = GoogleCalendarEventResource.model_validate(
            proxy_request_sync(
                ProxyRequest(
                    user_id=user_id,
                    toolkit=CALENDAR_TOOLKIT,
                    endpoint=endpoint,
                    method="GET",
                )
            )
        )

        rrule_parts = [f"FREQ={request.frequency}"]
        if request.interval != 1:
            rrule_parts.append(f"INTERVAL={request.interval}")
        if request.count > 0:
            rrule_parts.append(f"COUNT={request.count}")
        if request.until_date:
            until_formatted = request.until_date.replace("-", "")
            rrule_parts.append(f"UNTIL={until_formatted}")
        if request.by_day:
            rrule_parts.append(f"BYDAY={','.join(request.by_day)}")

        rrule = "RRULE:" + ";".join(rrule_parts)
        event.recurrence = [rrule]

        updated = GoogleCalendarEventResource.model_validate(
            _write_event(
                ProxyRequest(
                    user_id=user_id,
                    toolkit=CALENDAR_TOOLKIT,
                    endpoint=endpoint,
                    method="PUT",
                    # JSON-native fields: python and json dumps are identical
                    body=event.model_dump(mode="json"),  # pragma: no mutate
                )
            )
        )

        return {
            # JSON-native fields: python and json dumps are identical
            "event": updated.model_dump(mode="json"),  # pragma: no mutate
            "recurrence_rule": rrule,
        }

    @composio.tools.custom_tool(toolkit="GOOGLECALENDAR")
    @with_doc(CUSTOM_CREATE_EVENT_DOC)
    def CUSTOM_CREATE_EVENT(
        request: CreateEventInput,
        execute_request: ExecuteRequestFn,
        auth_credentials: dict[str, object],
    ) -> dict[str, object]:
        del execute_request  # unused: framework-mandated custom-tool signature
        log.set(tool={"integration": "google_calendar", "action": "create_event"})
        user_id = CustomToolAuthCredentials.parse(auth_credentials).user_id

        try:
            color_map, name_map = _run_sync(calendar_service.get_calendar_metadata_map(user_id))
        except Exception as e:
            _warn_metadata_unavailable(user_id, e)
            color_map, name_map = {}, {}

        created_events: list[CreatedEventSummary] = []
        errors: list[EventDraftFailure] = []

        prepared: list[
            tuple[
                int,
                SingleEventInput,
                GoogleCalendarEventDateTime,
                GoogleCalendarEventDateTime,
                ProxyRequest,
            ]
        ] = []

        for index, event in enumerate(request.events):
            try:
                start, end = _resolve_event_bounds(event)
            except ValueError as e:
                errors.append(EventDraftFailure(index=index, summary=event.summary, error=str(e)))
                continue

            body = GoogleCalendarEventWrite(
                summary=event.summary,
                start=start,
                end=end,
                description=event.description or None,
                location=event.location or None,
                attendees=(
                    [GoogleCalendarAttendee(email=email) for email in event.attendees]
                    if event.attendees
                    else None
                ),
                conferenceData=(
                    GoogleConferenceData(
                        createRequest=GoogleConferenceCreateRequest(
                            # naive local now() and UTC now() give the same epoch
                            requestId=f"meet_{index}_{int(datetime.now(UTC).timestamp())}",  # pragma: no mutate
                            conferenceSolutionKey=GoogleConferenceSolutionKey(type="hangoutsMeet"),
                        )
                    )
                    if event.create_meeting_room
                    else None
                ),
            )
            query: dict[str, str] = {"sendUpdates": "all"}
            if event.create_meeting_room:
                query["conferenceDataVersion"] = "1"

            # JSON-native fields: python and json dumps are identical
            event_body = body.model_dump(mode="json", exclude_none=True)  # pragma: no mutate
            prepared.append(
                (
                    index,
                    event,
                    start,
                    end,
                    ProxyRequest(
                        user_id=user_id,
                        toolkit=CALENDAR_TOOLKIT,
                        endpoint=calendar_events_endpoint(event.calendar_id),
                        method="POST",
                        body=event_body,
                        query=query,
                    ),
                )
            )

        def _create_one(
            item: tuple[
                int,
                SingleEventInput,
                GoogleCalendarEventDateTime,
                GoogleCalendarEventDateTime,
                ProxyRequest,
            ],
        ) -> CreatedEventSummary:
            index, event, start, end, proxy_req = item
            created_event = GoogleCalendarEventResource.model_validate(_write_event(proxy_req))
            return CreatedEventSummary(
                index=index,
                summary=event.summary,
                event_id=created_event.id,
                calendar_id=event.calendar_id,
                link=created_event.htmlLink,
                start=start,
                end=end,
            )

        created_events = _map_concurrent(prepared, _create_one)

        # JSON-native fields: python and json dumps are identical
        failures = [error.model_dump(mode="json") for error in errors]  # pragma: no mutate
        if errors and not created_events:
            raise ValueError(f"All events failed validation: {failures}")

        if created_events:
            displays = [
                CalendarEventDisplay(
                    summary=e.summary,
                    start_time=_extract_datetime(e.start),
                    end_time=_extract_datetime(e.end),
                    calendar_name=name_map.get(e.calendar_id, ""),
                    background_color=color_map.get(e.calendar_id, DEFAULT_CALENDAR_COLOR),
                )
                for e in created_events
            ]
            current_stream_writer()(tool_card("calendar_fetch_data", displays))

        # JSON-native fields: python and json dumps are identical
        created_dumps = [e.model_dump(mode="json") for e in created_events]  # pragma: no mutate
        return {
            "created": len(created_events) > 0,
            "created_events": created_dumps,
            "errors": failures,
        }

    @composio.tools.custom_tool(toolkit="GOOGLECALENDAR")
    def CUSTOM_GATHER_CONTEXT(
        request: GatherContextInput,
        execute_request: ExecuteRequestFn,
        auth_credentials: dict[str, object],
    ) -> dict[str, object]:
        """Get Google Calendar context snapshot: today's events, busy hours, free slots.

        Zero required parameters. Returns today's schedule for situational awareness.
        """
        del request, execute_request  # unused: framework-mandated custom-tool signature
        log.set(tool={"integration": "google_calendar", "action": "gather_context"})
        user_id = CustomToolAuthCredentials.parse(auth_credentials).user_id
        # No date: the day summary resolves "today" in the user's home timezone,
        # which this process cannot do (its own date may be a day off).
        return TypeAdapter(dict[str, object]).validate_python(
            execute_tool("GOOGLECALENDAR_CUSTOM_GET_DAY_SUMMARY", {}, user_id)
        )

    return [
        "GOOGLECALENDAR_CUSTOM_CREATE_EVENT",
        "GOOGLECALENDAR_CUSTOM_LIST_CALENDARS",
        "GOOGLECALENDAR_CUSTOM_GET_DAY_SUMMARY",
        "GOOGLECALENDAR_CUSTOM_FETCH_EVENTS",
        "GOOGLECALENDAR_CUSTOM_FIND_EVENT",
        "GOOGLECALENDAR_CUSTOM_FIND_FREE_TIME",
        "GOOGLECALENDAR_CUSTOM_GET_EVENT",
        "GOOGLECALENDAR_CUSTOM_DELETE_EVENT",
        "GOOGLECALENDAR_CUSTOM_PATCH_EVENT",
        "GOOGLECALENDAR_CUSTOM_ADD_RECURRENCE",
        "GOOGLECALENDAR_CUSTOM_GATHER_CONTEXT",
    ]
