import contextlib
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.v1.dependencies.google_scope_dependencies import require_integration_user_id
from app.decorators import tiered_rate_limit
from app.models.calendar_models import (
    BatchEventCreateFailure,
    BatchEventCreateRequest,
    BatchEventCreateResponse,
    BatchEventDeleteRequest,
    BatchEventDeleteResponse,
    BatchEventDeleteSuccess,
    BatchEventFailure,
    BatchEventUpdateRequest,
    BatchEventUpdateResponse,
    CalendarEventPageResponse,
    CalendarEventsQueryRequest,
    CalendarEventsResponse,
    CalendarListResponse,
    CalendarPreferencesResponse,
    CalendarPreferencesUpdate,
    CalendarPreferencesUpdateRequest,
    CalendarPreferencesUpdateResponse,
    EventCreateRequest,
    EventDeleteRequest,
    EventDeleteResponse,
    EventUpdateRequest,
    GoogleCalendarEventResource,
    ProposalConfirmResponse,
)
from app.services import calendar_service
from app.services.analytics_service import capture
from app.services.calendar.mail_ingest import confirm_proposal
from app.services.calendar_service import (
    delete_calendar_event,
    update_calendar_event,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.calendars import (
    CalendarEventCreated,
    CalendarEventDeleted,
    CalendarEventUpdated,
    CalendarPreferencesUpdated,
)
from shared.py.wide_events import log

router = APIRouter()


@router.get("/calendar/list", summary="Get Calendar List")
async def get_calendar_list(
    user_id: str = Depends(require_integration_user_id("calendar")),
) -> CalendarListResponse:
    """Retrieve the list of calendars for the authenticated user."""
    try:
        log.set(user={"id": user_id}, calendar={"operation": "list_calendars"})

        calendars = await calendar_service.list_calendars(user_id)
        log.set(
            calendar={
                "operation": "list_calendars",
                "event_count": len(calendars.items),
            }
        )
        return calendars
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/calendar/events/query", summary="Query Events from Selected Calendars")
async def query_events(
    request: CalendarEventsQueryRequest,
    user_id: str = Depends(require_integration_user_id("calendar")),
) -> CalendarEventsResponse:
    """
    Query events from selected calendars using POST to avoid URL length limits.
    """
    try:
        time_min = None
        time_max = None
        if request.start_date:
            try:
                start_dt = datetime.strptime(request.start_date, "%Y-%m-%d").replace(tzinfo=UTC)
                time_min = start_dt.isoformat()
            except ValueError as e:
                raise HTTPException(
                    status_code=400, detail="Invalid start_date format. Use YYYY-MM-DD"
                ) from e

        if request.end_date:
            try:
                end_dt = datetime.strptime(request.end_date, "%Y-%m-%d").replace(tzinfo=UTC)
                end_dt = end_dt + timedelta(days=1)
                time_max = end_dt.isoformat()
            except ValueError as e:
                raise HTTPException(
                    status_code=400, detail="Invalid end_date format. Use YYYY-MM-DD"
                ) from e

        time_range_days = None
        if time_min and time_max:
            with contextlib.suppress(Exception):
                time_range_days = (
                    datetime.fromisoformat(time_max) - datetime.fromisoformat(time_min)
                ).days

        log.set(
            user={"id": user_id},
            calendar={
                "operation": "get_events",
                "calendar_id": None,
                "time_range_days": time_range_days,
            },
        )

        result = await calendar_service.get_calendar_events(
            user_id=user_id,
            selected_calendars=request.selected_calendars,
            time_min=time_min,
            time_max=time_max,
            max_results=request.max_results,
            fetch_all=request.fetch_all,
        )
        log.set(
            calendar={
                "operation": "get_events",
                "event_count": len(result.events),
            }
        )
        return result
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.get("/calendar/events", summary="Get Calendar Events (Simple Queries)")
async def get_events(
    selected_calendars: list[str] | None = Query(None),
    start_date: str | None = None,
    end_date: str | None = None,
    max_results: int = Query(100, ge=1, le=250),
    fetch_all: bool = Query(False, description="Fetch ALL events in date range"),
    user_id: str = Depends(require_integration_user_id("calendar")),
) -> CalendarEventsResponse:
    """Get calendar events using GET — ideal for simple queries with few parameters."""
    try:
        time_min = None
        time_max = None

        if start_date:
            try:
                start_dt = datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=UTC)
                time_min = start_dt.isoformat()
            except ValueError as e:
                raise HTTPException(
                    status_code=400, detail="Invalid start_date format. Use YYYY-MM-DD"
                ) from e

        if end_date:
            try:
                end_dt = datetime.strptime(end_date, "%Y-%m-%d").replace(tzinfo=UTC)
                end_dt = end_dt + timedelta(days=1)
                time_max = end_dt.isoformat()
            except ValueError as e:
                raise HTTPException(
                    status_code=400, detail="Invalid end_date format. Use YYYY-MM-DD"
                ) from e

        time_range_days = None
        if time_min and time_max:
            with contextlib.suppress(Exception):
                time_range_days = (
                    datetime.fromisoformat(time_max) - datetime.fromisoformat(time_min)
                ).days

        log.set(
            user={"id": user_id},
            calendar={
                "operation": "get_events",
                "calendar_id": None,
                "time_range_days": time_range_days,
            },
        )

        result = await calendar_service.get_calendar_events(
            user_id=user_id,
            selected_calendars=selected_calendars,
            time_min=time_min,
            time_max=time_max,
            max_results=max_results,
            fetch_all=fetch_all,
        )
        log.set(
            calendar={
                "operation": "get_events",
                "event_count": len(result.events),
            }
        )
        return result
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.get("/calendar/{calendar_id}/events", summary="Get Events by Calendar ID")
async def get_events_by_calendar(
    calendar_id: str,
    start_date: str | None = None,
    end_date: str | None = None,
    page_token: str | None = None,
    user_id: str = Depends(require_integration_user_id("calendar")),
) -> CalendarEventPageResponse:
    """Fetch events for a specific calendar identified by its ID."""
    try:
        time_min = None
        time_max = None

        if start_date:
            try:
                start_dt = datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=UTC)
                time_min = start_dt.isoformat()
            except ValueError as e:
                raise HTTPException(
                    status_code=400, detail="Invalid start_date format. Use YYYY-MM-DD"
                ) from e

        if end_date:
            try:
                end_dt = datetime.strptime(end_date, "%Y-%m-%d").replace(tzinfo=UTC)
                end_dt = end_dt + timedelta(days=1)
                time_max = end_dt.isoformat()
            except ValueError as e:
                raise HTTPException(
                    status_code=400, detail="Invalid end_date format. Use YYYY-MM-DD"
                ) from e

        time_range_days = None
        if time_min and time_max:
            with contextlib.suppress(Exception):
                time_range_days = (
                    datetime.fromisoformat(time_max) - datetime.fromisoformat(time_min)
                ).days

        log.set(
            user={"id": user_id},
            calendar={
                "operation": "get_events",
                "calendar_id": calendar_id,
                "time_range_days": time_range_days,
            },
        )

        result = await calendar_service.get_calendar_events_by_id(
            calendar_id=calendar_id,
            user_id=user_id,
            page_token=page_token,
            time_min=time_min,
            time_max=time_max,
        )
        log.set(
            calendar={
                "operation": "get_events",
                "event_count": len(result.events),
            }
        )
        return result
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/calendar/event", summary="Create a Calendar Event")
@tiered_rate_limit("calendar_management")
async def create_event(
    event: EventCreateRequest,
    user_id: str = Depends(require_integration_user_id("calendar")),
) -> GoogleCalendarEventResource:
    """Create a new calendar event."""
    try:
        log.set(
            user={"id": user_id},
            calendar={
                "operation": "create_event",
                "calendar_id": event.calendar_id,
            },
        )

        created = await calendar_service.create_calendar_event(event, user_id)
        capture(
            UserId(user_id),
            CalendarEventCreated(
                is_all_day=event.is_all_day,
                has_description=bool(event.description),
                has_recurrence=event.recurrence is not None,
                recurrence_frequency=(
                    event.recurrence.rrule.frequency if event.recurrence else None
                ),
            ),
        )
        return created
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.get("/calendar/preferences", summary="Get User Calendar Preferences")
async def get_calendar_preferences(
    user_id: str = Depends(require_integration_user_id("calendar")),
) -> CalendarPreferencesResponse:
    """Retrieve the user's selected calendar preferences from the database."""
    try:
        log.set(user={"id": user_id}, calendar={"operation": "get_preferences"})
        return await calendar_service.get_user_calendar_preferences(user_id)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.put("/calendar/preferences", summary="Update User Calendar Preferences")
@tiered_rate_limit("calendar_management")
async def update_calendar_preferences(
    preferences: CalendarPreferencesUpdateRequest,
    user_id: str = Depends(require_integration_user_id("calendar")),
) -> CalendarPreferencesUpdateResponse:
    """Update the user's selected calendar preferences in the database."""
    try:
        log.set(user={"id": user_id}, calendar={"operation": "update_preferences"})
        result = await calendar_service.update_user_calendar_preferences(
            user_id,
            preferences.selected_calendars,
            proactive=CalendarPreferencesUpdate(
                prep_lead_minutes=preferences.prep_lead_minutes,
                packet_lead_minutes=preferences.packet_lead_minutes,
                auto_add_provider_bookings=preferences.auto_add_provider_bookings,
                all_day_reminders=preferences.all_day_reminders,
            ),
        )
        capture(UserId(user_id), CalendarPreferencesUpdated())
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/calendar/proposals/{todo_id}/confirm", summary="Confirm a Proposed Calendar Event")
@tiered_rate_limit("calendar_management")
async def confirm_calendar_proposal(
    todo_id: str,
    user_id: str = Depends(require_integration_user_id("calendar")),
) -> ProposalConfirmResponse:
    """Create the event one mail proposal todo names, and complete the proposal."""
    log.set(user={"id": user_id}, calendar={"operation": "confirm_proposal", "todo_id": todo_id})
    try:
        outcome = await confirm_proposal(user_id, todo_id)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e
    if outcome.reason == "not_found":
        raise HTTPException(status_code=404, detail="Proposed event not found")
    if outcome.reason in ("already_completed", "unpaid"):
        raise HTTPException(status_code=409, detail=outcome.reason)
    if not outcome.confirmed:
        raise HTTPException(status_code=422, detail=outcome.reason)
    log.set(calendar={"event_id": outcome.event_id})
    return ProposalConfirmResponse(
        todo_id=outcome.todo_id, event_id=outcome.event_id, confirmed=True
    )


@router.delete("/calendar/event", summary="Delete a Calendar Event")
@tiered_rate_limit("calendar_management")
async def delete_event(
    event: EventDeleteRequest,
    user_id: str = Depends(require_integration_user_id("calendar")),
) -> EventDeleteResponse:
    """Delete a calendar event."""
    try:
        log.set(user={"id": user_id}, calendar={"operation": "delete_event"})

        deleted = await delete_calendar_event(event, user_id)
        capture(UserId(user_id), CalendarEventDeleted())
        return deleted
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.put("/calendar/event", summary="Update a Calendar Event")
@tiered_rate_limit("calendar_management")
async def update_event(
    event: EventUpdateRequest,
    user_id: str = Depends(require_integration_user_id("calendar")),
) -> GoogleCalendarEventResource:
    """Update a calendar event."""
    try:
        log.set(user={"id": user_id}, calendar={"operation": "update_event"})

        updated = await update_calendar_event(event, user_id)
        capture(UserId(user_id), CalendarEventUpdated())
        return updated
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/calendar/events/batch", summary="Create Multiple Calendar Events")
@tiered_rate_limit("calendar_management")
async def create_events_batch(
    batch_request: BatchEventCreateRequest,
    user_id: str = Depends(require_integration_user_id("calendar")),
) -> BatchEventCreateResponse:
    """Create multiple calendar events in a batch operation."""
    try:
        log.set(user={"id": user_id}, calendar={"operation": "batch_create"})

        successful: list[GoogleCalendarEventResource] = []
        failed: list[BatchEventCreateFailure] = []

        for event in batch_request.events:
            try:
                created_event = await calendar_service.create_calendar_event(event, user_id)
            except Exception as e:
                log.warning(
                    "calendar batch item failed",
                    operation="batch_create",
                    error_type=type(e).__name__,
                )
                failed.append(BatchEventCreateFailure(event=event.summary, error=str(e)))
                continue
            successful.append(created_event)

        capture(
            UserId(user_id),
            CalendarEventCreated(
                batch_size=len(batch_request.events),
                success_count=len(successful),
                failure_count=len(failed),
            ),
        )
        return BatchEventCreateResponse(successful=successful, failed=failed)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.put("/calendar/events/batch", summary="Update Multiple Calendar Events")
@tiered_rate_limit("calendar_management")
async def update_events_batch(
    batch_request: BatchEventUpdateRequest,
    user_id: str = Depends(require_integration_user_id("calendar")),
) -> BatchEventUpdateResponse:
    """Update multiple calendar events in a batch operation."""
    try:
        log.set(user={"id": user_id}, calendar={"operation": "batch_update"})

        successful: list[GoogleCalendarEventResource] = []
        failed: list[BatchEventFailure] = []

        for event in batch_request.events:
            try:
                updated_event = await update_calendar_event(event, user_id)
            except Exception as e:
                log.warning(
                    "calendar batch item failed",
                    operation="batch_update",
                    event_id=event.event_id,
                    error_type=type(e).__name__,
                )
                failed.append(BatchEventFailure(event_id=event.event_id, error=str(e)))
                continue
            successful.append(updated_event)

        capture(
            UserId(user_id),
            CalendarEventUpdated(
                batch_size=len(batch_request.events),
                success_count=len(successful),
                failure_count=len(failed),
            ),
        )
        return BatchEventUpdateResponse(successful=successful, failed=failed)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.delete("/calendar/events/batch", summary="Delete Multiple Calendar Events")
@tiered_rate_limit("calendar_management")
async def delete_events_batch(
    batch_request: BatchEventDeleteRequest,
    user_id: str = Depends(require_integration_user_id("calendar")),
) -> BatchEventDeleteResponse:
    """Delete multiple calendar events in a batch operation."""
    try:
        log.set(user={"id": user_id}, calendar={"operation": "batch_delete"})

        successful: list[BatchEventDeleteSuccess] = []
        failed: list[BatchEventFailure] = []

        for event in batch_request.events:
            try:
                await delete_calendar_event(event, user_id)
                successful.append(
                    BatchEventDeleteSuccess(event_id=event.event_id, calendar_id=event.calendar_id)
                )
            except Exception as e:
                log.warning(
                    "calendar batch item failed",
                    operation="batch_delete",
                    event_id=event.event_id,
                    error_type=type(e).__name__,
                )
                failed.append(BatchEventFailure(event_id=event.event_id, error=str(e)))

        capture(
            UserId(user_id),
            CalendarEventDeleted(
                batch_size=len(batch_request.events),
                success_count=len(successful),
                failure_count=len(failed),
            ),
        )
        return BatchEventDeleteResponse(successful=successful, failed=failed)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e
