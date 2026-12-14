"""
Google Calendar trigger handler.

Handles all calendar-specific trigger logic including:
- Multi-calendar registration
- "All calendars" expansion
- Event-to-workflow matching
"""

from collections.abc import Mapping
from typing import ClassVar, Final

from app.constants.log_tags import LogTag
from app.db.repositories.workflows import workflow_repository
from app.models.composio_schemas import (
    GoogleCalendarEventCreatedPayload,
    GoogleCalendarEventStartingSoonPayload,
    GoogleCalendarEventStartingSoonTriggerConfig,
)
from app.models.trigger_configs import (
    CalendarEventCreatedConfig,
    CalendarEventStartingSoonConfig,
)
from app.models.workflow_models import TriggerConfig, Workflow
from app.services.triggers.base import TriggerEventResult, TriggerHandler
from app.utils.exceptions import TriggerRegistrationError
from shared.py.wide_events import TriggerContext, log

STARTING_SOON_EVENT: Final = "GOOGLECALENDAR_EVENT_STARTING_SOON_TRIGGER"


class CalendarTriggerHandler(TriggerHandler):
    """Handler for Google Calendar triggers."""

    # Trigger names this handler supports
    SUPPORTED_TRIGGERS: ClassVar[list[str]] = [
        "calendar_event_created",
        "calendar_event_starting_soon",
    ]

    # Composio event types this handler processes
    SUPPORTED_EVENTS: ClassVar[set[str]] = {
        "GOOGLECALENDAR_GOOGLE_CALENDAR_EVENT_CREATED_TRIGGER",
        STARTING_SOON_EVENT,
    }

    # Mapping from trigger_name to Composio slug
    TRIGGER_TO_COMPOSIO: ClassVar[dict[str, str]] = {
        "calendar_event_created": "GOOGLECALENDAR_GOOGLE_CALENDAR_EVENT_CREATED_TRIGGER",
        "calendar_event_starting_soon": STARTING_SOON_EVENT,
    }

    @property
    def trigger_names(self) -> list[str]:
        return self.SUPPORTED_TRIGGERS

    @property
    def event_types(self) -> set[str]:
        return self.SUPPORTED_EVENTS

    def occurrence_key(self, event_type: str, data: Mapping[str, object]) -> str | None:
        """Key a starting-soon event by event and start, so one meeting fires once across calendars.

        "All calendars" subscribes every calendar, and a shared meeting arrives once per calendar
        it sits on. The start is part of the key so a rescheduled meeting reminds again.
        """
        if event_type != STARTING_SOON_EVENT:
            return None
        event = GoogleCalendarEventStartingSoonPayload.model_validate(data)
        if not event.event_id:
            return None
        return f"{event.event_id}:{event.start_time or event.start_timestamp}"

    async def process_event(
        self,
        event_type: str,
        trigger_id: str | None,
        user_id: str | None,
        data: dict[str, object],
    ) -> TriggerEventResult:
        """Spawn the per-event todo for a created event, then run the shared fan-out."""
        if event_type == "GOOGLECALENDAR_GOOGLE_CALENDAR_EVENT_CREATED_TRIGGER" and user_id:
            await self._spawn_created_todo(user_id, data)
        return await super().process_event(event_type, trigger_id, user_id, data)

    async def _spawn_created_todo(self, user_id: str, data: dict[str, object]) -> None:
        """Fetch the full created event (the trigger payload has no attendees/RSVP) and spawn.

        A spawn failure is logged loudly and never blocks the workflow fan-out:
        SCAN reconciliation re-derives the todo within one cycle.
        """
        # Deferred imports: the spawner chain re-enters the trigger-handler modules.
        from app.services import calendar_service  # noqa: PLC0415 -- calendar cycle
        from app.services.calendar.spawn import spawn_event_todo  # noqa: PLC0415 -- calendar cycle

        try:
            payload = GoogleCalendarEventCreatedPayload.model_validate(data)
            if not payload.event_id:
                log.info("calendar.spawn_no_event_id", user_id=user_id)
                return
            event = await calendar_service.get_calendar_event(
                payload.calendar_id or "primary", payload.event_id, user_id
            )
            if event is None:
                log.info("calendar.spawn_event_gone", user_id=user_id, event_id=payload.event_id)
                return
            outcome = await spawn_event_todo(user_id, event)
            log.set(
                calendar_spawn={
                    "event_id": payload.event_id,
                    "todo_id": outcome.todo_id,
                    "reason": outcome.reason.value,
                }
            )
        except Exception as exc:
            log.error(
                "calendar.spawn_failed",
                user_id=user_id,
                error_type=type(exc).__name__,
                error=str(exc),
                exc_info=True,
            )

    async def register(
        self,
        user_id: str,
        _owner_id: str,
        trigger_name: str,
        trigger_config: TriggerConfig,
    ) -> list[str]:
        """Register calendar triggers in parallel, one per calendar id, with rollback.

        Multi-calendar registration creates one Composio trigger per calendar id
        for proper event matching. Raises TriggerRegistrationError if any fail.
        """
        trigger_data = trigger_config.trigger_data

        # Validate trigger_data type based on trigger_name
        if trigger_name == "calendar_event_created":
            if not isinstance(trigger_data, CalendarEventCreatedConfig):
                raise TypeError(
                    f"Expected CalendarEventCreatedConfig for trigger '{trigger_name}', "
                    f"but got {type(trigger_data).__name__ if trigger_data else 'None'}"
                )
            calendar_ids = trigger_data.calendar_ids
        elif trigger_name == "calendar_event_starting_soon":
            if not isinstance(trigger_data, CalendarEventStartingSoonConfig):
                raise TypeError(
                    f"Expected CalendarEventStartingSoonConfig for trigger '{trigger_name}', "
                    f"but got {type(trigger_data).__name__ if trigger_data else 'None'}"
                )
            calendar_ids = trigger_data.calendar_ids
        else:
            raise TriggerRegistrationError(
                f"Unknown calendar trigger: {trigger_name}",
                trigger_name,
            )

        composio_slug = self.TRIGGER_TO_COMPOSIO.get(trigger_name)
        if not composio_slug:
            raise TriggerRegistrationError(
                f"Unknown calendar trigger: {trigger_name}",
                trigger_name,
            )

        if calendar_ids == ["all"]:
            calendar_ids = await self._fetch_user_calendars(user_id)

        if not calendar_ids:
            return []

        configs: list[dict[str, object]]
        if isinstance(trigger_data, CalendarEventStartingSoonConfig):
            configs = [
                GoogleCalendarEventStartingSoonTriggerConfig(
                    calendar_id=calendar_id,
                    minutes_before_start=trigger_data.minutes_before_start,
                    include_all_day=trigger_data.include_all_day,
                ).model_dump(by_alias=True)
                for calendar_id in calendar_ids
            ]
        else:
            configs = [{"calendarId": calendar_id} for calendar_id in calendar_ids]

        log.set(
            trigger_name=trigger_name,
            composio_slug=composio_slug,
            calendar_count=len(calendar_ids),
            minutes_before_start=(
                trigger_data.minutes_before_start
                if isinstance(trigger_data, CalendarEventStartingSoonConfig)
                else None
            ),
            trigger=TriggerContext(
                operation="register",
                trigger_type=trigger_name,
                integration_id="google_calendar",
            ),
        )

        # Use the base class helper for parallel registration with rollback
        trigger_ids = await self._register_triggers_parallel(
            user_id=user_id,
            trigger_name=trigger_name,
            configs=configs,
            composio_slug=composio_slug,
        )
        log.set(composio_trigger_ids=trigger_ids, trigger_ids_count=len(trigger_ids))
        log.set_ns("trigger", result_count=len(trigger_ids))
        return trigger_ids

    async def find_workflows(
        self, event_type: str, trigger_id: str, data: Mapping[str, object]
    ) -> list[Workflow]:
        """Find workflows matching a calendar trigger event."""
        log.set_ns("trigger", integration_id="google_calendar", trigger_type=event_type)
        try:
            # optional: validate payload for calendar events
            # Validate payload based on event type
            if "event_created" in event_type.lower():
                try:
                    GoogleCalendarEventCreatedPayload.model_validate(data)
                except Exception as e:
                    log.debug(
                        f"{LogTag.TRIGGER} Calendar event created payload validation failed",
                        error=str(e),
                        error_type=type(e).__name__,
                    )
            elif "event_starting_soon" in event_type.lower():
                try:
                    GoogleCalendarEventStartingSoonPayload.model_validate(data)
                except Exception as e:
                    log.debug(
                        f"{LogTag.TRIGGER} Calendar event starting soon payload validation failed",
                        error=str(e),
                        error_type=type(e).__name__,
                    )

            workflows: list[Workflow] = []
            workflows.extend(await workflow_repository.find_active_by_composio_trigger(trigger_id))
            return workflows

        except Exception as e:
            log.error(
                f"{LogTag.TRIGGER} Error finding workflows for trigger",
                trigger_id=trigger_id,
                error=str(e),
                error_type=type(e).__name__,
            )
            return []

    async def _fetch_user_calendars(self, user_id: str) -> list[str]:
        """Fetch the user's calendar IDs, for calendar_ids ["all"].

        A failed fetch raises: registering only primary would silently drop every other calendar.
        """
        # Deferred import: breaks circular import: calendar_service chain re-enters the trigger-handler modules
        from app.services import calendar_service  # noqa: PLC0415 -- calendar cycle

        calendar_list = await calendar_service.list_calendars(user_id)

        # An `items`-less payload means Google told us nothing about the user's
        # calendars, which is not the same as "the user has zero calendars" —
        # only the former falls back to primary.
        if "items" in calendar_list.model_fields_set:
            return [cal.id for cal in calendar_list.items]
        return ["primary"]


calendar_trigger_handler = CalendarTriggerHandler()
