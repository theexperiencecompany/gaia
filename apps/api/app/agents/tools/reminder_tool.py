"""Reminder LangChain tools."""

from datetime import UTC, datetime
import json
from typing import Annotated, cast

from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import tool

from app.constants.log_tags import LogTag
from app.constants.reminders import REMINDER_ALREADY_EXISTS_RESULT
from app.decorators import with_doc, with_rate_limiting
from app.models.agent_config import home_timezone_from_config
from app.models.agent_models import read_agent_configurable
from app.models.reminder_models import (
    CreateReminderToolRequest,
    ReminderStatus,
    ReminderUpdate,
    StaticReminderPayload,
    parse_local_datetime,
)
from app.services.reminder_service import reminder_scheduler
from app.templates.docstrings.reminder_tool_docs import (
    CREATE_REMINDER,
    DELETE_REMINDER,
    GET_REMINDER,
    LIST_USER_REMINDERS,
    SEARCH_REMINDERS,
    UPDATE_REMINDER,
)
from app.utils.errors import ReminderRingsTwiceError, ReminderTimePassedError
from app.utils.schedule import InvalidScheduleError, validate_recurring_schedule
from shared.py.wide_events import log


@tool()
@with_rate_limiting("reminder_operations")
@with_doc(CREATE_REMINDER)
async def create_reminder_tool(
    config: RunnableConfig,
    payload: Annotated[
        StaticReminderPayload,
        "The title and body the user reads",
    ],
    repeat: Annotated[
        str | None,
        "5-field cron (minute hour day month weekday) for recurring reminders; fires at most once an hour",
    ] = None,
    delay_seconds: Annotated[
        int | None,
        "Seconds from now, for 'in N minutes' or hours ('remind me in 1 minute' is 60). "
        "scheduled_at and timezone_offset are ignored when it is set.",
    ] = None,
    scheduled_at: Annotated[
        str | None,
        "The clock time it fires, YYYY-MM-DD HH:MM:SS. Work the date out from the user's "
        "local time in your context, never from UTC.",
    ] = None,
    timezone_offset: Annotated[
        str | None,
        "(+|-)HH:MM, only when the user names a timezone.",
    ] = None,
    max_occurrences: Annotated[
        int | None,
        "How many times it runs, when the user sets a limit.",
    ] = None,
    stop_after: Annotated[
        str | None,
        "No runs after this time, YYYY-MM-DD HH:MM:SS.",
    ] = None,
    stop_after_timezone_offset: Annotated[
        str | None,
        "(+|-)HH:MM for stop_after, only when the user names a timezone.",
    ] = None,
) -> dict[str, str] | str:
    """Create a new reminder tool function."""
    try:
        log.set(tool={"name": "create_reminder_tool", "action": "create"})
        configurable = read_agent_configurable(config)
        user_id = configurable.user_id
        if not user_id:
            return {"error": "User ID is required to create a reminder"}
        if repeat is not None:
            validate_recurring_schedule(repeat)

        # Create the tool request model which handles all validation and conversion
        tool_request = CreateReminderToolRequest(
            payload=payload,
            repeat=repeat,
            delay_seconds=delay_seconds,
            scheduled_at=scheduled_at,
            timezone_offset=timezone_offset,
            max_occurrences=max_occurrences,
            stop_after=stop_after,
            stop_after_timezone_offset=stop_after_timezone_offset,
            # Absolute times and the recurrence run in the user's HOME zone (from
            # the agent config), so "daily at 9am" fires at 9am home wherever they
            # are; relative delays are computed from the server's current instant.
            home_timezone=home_timezone_from_config(config).value,
            # The chat this reminder was created in — delivered back into it when
            # it fires. None for a non-chat root (e.g. a REST/UI-created reminder).
            source_conversation_id=configurable.conversation_id,
        )

        request_model = tool_request.to_create_reminder_request()

        creation = await reminder_scheduler.create_reminder(request_model, user_id=user_id)
        if not creation.created:
            return REMINDER_ALREADY_EXISTS_RESULT

        return "Reminder created successfully"

    except InvalidScheduleError as e:
        log.warning(f"{LogTag.TOOL} Reminder schedule refused", schedule_rejection=e.reason.value)
        return e.as_tool_error()
    except ValueError as e:
        log.error(f"{LogTag.TOOL} Validation error", error_type=type(e).__name__)
        return {"error": str(e)}
    except Exception as e:
        log.exception(f"{LogTag.TOOL} Exception occurred while creating reminder")
        return {"error": str(e)}


@tool(parse_docstring=True)
@with_rate_limiting("reminder_operations")
@with_doc(LIST_USER_REMINDERS)
async def list_user_reminders_tool(
    config: RunnableConfig,
    status: Annotated[
        ReminderStatus | None,
        "Filter by reminder status (scheduled, completed, cancelled, paused)",
    ] = None,
) -> dict[str, str] | list[dict[str, object]]:
    """List user reminders tool function."""
    try:
        log.set(tool={"name": "list_user_reminders_tool", "action": "list"})
        user_id = read_agent_configurable(config).user_id
        if not user_id:
            return {"error": "User ID is required to list reminders"}

        reminders = await reminder_scheduler.list_user_reminders(
            user_id=user_id, status=status, limit=100, skip=0
        )
        # mode="json" ISO-formats datetimes: a python-mode dump keeps native
        # datetime objects, which are not JSON-safe at the tool boundary.
        return [r.model_dump(mode="json") for r in reminders]
    except Exception as e:
        log.exception(f"{LogTag.TOOL} Exception occurred while listing reminders")
        return {"error": str(e)}


# Define get_reminder_tool
@tool(parse_docstring=True)
@with_rate_limiting("reminder_operations")
@with_doc(GET_REMINDER)
async def get_reminder_tool(
    config: RunnableConfig,
    reminder_id: Annotated[str, "The unique identifier of the reminder"],
) -> dict[str, object]:
    """Get full details of a specific reminder by ID"""
    try:
        log.set(tool={"name": "get_reminder_tool", "action": "get"})
        user_id = read_agent_configurable(config).user_id
        if not user_id:
            return {"error": "User ID is required to get reminder"}

        reminder = await reminder_scheduler.get_reminder(reminder_id, user_id)
        if reminder:
            return cast("dict[str, object]", reminder.model_dump(mode="json"))
        return {"error": "Reminder not found"}
    except Exception as e:
        log.exception(f"{LogTag.TOOL} Exception occurred while getting reminder")
        return {"error": str(e)}


# Define delete_reminder_tool
@tool(parse_docstring=True)
@with_rate_limiting("reminder_operations")
@with_doc(DELETE_REMINDER)
async def delete_reminder_tool(
    config: RunnableConfig,
    reminder_id: Annotated[str, "The unique identifier of the reminder to cancel"],
) -> dict[str, str]:
    """Cancel a scheduled reminder by ID"""
    try:
        log.set(tool={"name": "delete_reminder_tool", "action": "delete"})
        user_id = read_agent_configurable(config).user_id
        if not user_id:
            log.error(f"{LogTag.TOOL} Missing user_id in config")
            return {"error": "User ID is required to delete reminder"}

        success = await reminder_scheduler.cancel_task(reminder_id, user_id)
        if success:
            return {"status": "cancelled"}
        return {"error": "Failed to cancel reminder"}
    except Exception as e:
        log.exception(f"{LogTag.TOOL} Exception occurred while deleting reminder")
        return {"error": str(e)}


def _move(update: ReminderUpdate, moved_to: datetime) -> None:
    """Set the reminder again for a time still to come, whatever stopped it before."""
    if moved_to <= datetime.now(UTC):
        raise ReminderTimePassedError(
            message=f"{moved_to.isoformat()} has passed", fix="Pick a time still to come."
        )
    update.scheduled_at = moved_to
    update.status = ReminderStatus.SCHEDULED
    update.pause_reason = None


# Define update_reminder_tool
@tool(parse_docstring=True)
@with_rate_limiting("reminder_operations")
@with_doc(UPDATE_REMINDER)
async def update_reminder_tool(
    config: RunnableConfig,
    reminder_id: Annotated[str, "The unique identifier of the reminder to update"],
    scheduled_at: Annotated[
        str | None,
        "The new clock time it fires next, YYYY-MM-DD HH:MM:SS, in the user's local time. "
        "Moves a reminder; one that already fired or was paused is set again.",
    ] = None,
    timezone_offset: Annotated[
        str | None,
        "(+|-)HH:MM for scheduled_at, only when the user names a timezone.",
    ] = None,
    repeat: Annotated[
        str | None,
        "5-field cron (minute hour day month weekday) for recurring reminders; fires at most once an hour (optional)",
    ] = None,
    max_occurrences: Annotated[
        int | None, "Maximum number of times to run the reminder (optional)"
    ] = None,
    stop_after: Annotated[
        str | None,
        "Date/time after which no more runs (YYYY-MM-DD HH:MM:SS format, optional)",
    ] = None,
    stop_after_timezone_offset: Annotated[
        str | None,
        "Timezone offset for stop_after in (+|-)HH:MM format. Only use if user explicitly mentions a timezone.",
    ] = None,
    payload: Annotated[
        dict[str, object] | None, "Additional data for the reminder task (optional)"
    ] = None,
) -> dict[str, str]:
    """Update attributes of an existing reminder"""
    try:
        log.set(tool={"name": "update_reminder_tool", "action": "update"})
        user_id = read_agent_configurable(config).user_id
        if not user_id:
            return {"error": "User ID is required to update reminder"}

        # Assigned field-by-field rather than via the constructor: only touched
        # fields land in model_fields_set, which exclude_unset relies on to
        # avoid nulling fields this update never mentions.
        update = ReminderUpdate()
        home = home_timezone_from_config(config)
        if scheduled_at:
            _move(update, parse_local_datetime(scheduled_at, timezone_offset, home, "scheduled_at"))
        if repeat is not None:
            update.repeat = validate_recurring_schedule(repeat)
        if max_occurrences is not None:
            update.max_occurrences = max_occurrences
        if stop_after:
            update.stop_after = parse_local_datetime(
                stop_after, stop_after_timezone_offset, home, "stop_after"
            )
        if payload is not None:
            update.payload = StaticReminderPayload.model_validate(payload)

        success = await reminder_scheduler.update_reminder(reminder_id, update, user_id)
        if success:
            return {"status": "updated"}
        log.error(f"{LogTag.TOOL} Failed to update reminder")
        return {"error": "Failed to update reminder"}
    except InvalidScheduleError as e:
        log.warning(f"{LogTag.TOOL} Reminder schedule refused", schedule_rejection=e.reason.value)
        return e.as_tool_error()
    except (ReminderRingsTwiceError, ReminderTimePassedError) as e:
        return {"error": f"{e.message}. {e.fix}"}
    except Exception as e:
        log.exception(f"{LogTag.TOOL} Exception occurred while updating reminder")
        return {"error": str(e)}


# Define search_reminders_tool
@tool(parse_docstring=True)
@with_rate_limiting("reminder_operations")
@with_doc(SEARCH_REMINDERS)
async def search_reminders_tool(
    config: RunnableConfig,
    query: Annotated[str, "Search keyword(s) to match against reminders"],
) -> dict[str, str] | list[dict[str, object]]:
    """Search reminders by keyword or content"""
    try:
        log.set(tool={"name": "search_reminders_tool", "action": "search"})
        user_id = read_agent_configurable(config).user_id
        if not user_id:
            log.error(f"{LogTag.TOOL} Missing user_id in config")
            return {"error": "User ID is required to search reminders"}

        reminders = await reminder_scheduler.list_user_reminders(user_id=user_id, limit=100, skip=0)

        results: list[dict[str, object]] = []
        for r in reminders:
            # mode="json" ISO-formats datetimes — a python-mode dump keeps native
            # datetime objects that stdlib json.dumps cannot encode (#917).
            rd = r.model_dump(mode="json")
            if query.lower() in json.dumps(rd).lower():
                results.append(rd)

        return results
    except Exception as e:
        log.exception(f"{LogTag.TOOL} Exception occurred while searching reminders")
        return {"error": str(e)}


tools = [
    create_reminder_tool,
    list_user_reminders_tool,
    get_reminder_tool,
    delete_reminder_tool,
    update_reminder_tool,
    search_reminders_tool,
]
