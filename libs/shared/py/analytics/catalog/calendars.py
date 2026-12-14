"""Calendar events."""

from typing import ClassVar

from shared.py.analytics.catalog.base import ServerEvent
from shared.py.analytics.catalog.properties import Identifier

__all__ = [
    "CalendarEventConfirmed",
    "CalendarEventCreated",
    "CalendarEventDeleted",
    "CalendarEventProposed",
    "CalendarEventUpdated",
    "CalendarPacketDelivered",
    "CalendarPreferencesUpdated",
    "CalendarTodoSpawned",
]


class CalendarEventCreated(ServerEvent):
    """A user created one calendar event, or a batch of them."""

    event: ClassVar[str] = "calendar:event_created"
    budget_per_user_day: ClassVar[int] = 50

    is_all_day: bool | None = None
    has_description: bool | None = None
    has_recurrence: bool | None = None
    recurrence_frequency: Identifier | None = None
    batch_size: int | None = None
    success_count: int | None = None
    failure_count: int | None = None


class CalendarEventUpdated(ServerEvent):
    """A user updated one calendar event, or a batch of them."""

    event: ClassVar[str] = "calendar:event_updated"
    budget_per_user_day: ClassVar[int] = 50

    batch_size: int | None = None
    success_count: int | None = None
    failure_count: int | None = None


class CalendarEventDeleted(ServerEvent):
    """A user deleted one calendar event, or a batch of them."""

    event: ClassVar[str] = "calendar:event_deleted"
    budget_per_user_day: ClassVar[int] = 50

    batch_size: int | None = None
    success_count: int | None = None
    failure_count: int | None = None


class CalendarPreferencesUpdated(ServerEvent):
    """A user changed which calendars are selected."""

    event: ClassVar[str] = "calendar:preferences_updated"
    budget_per_user_day: ClassVar[int] = 50


class CalendarTodoSpawned(ServerEvent):
    """GAIA opened the per-event tracked todo for one calendar occurrence."""

    event: ClassVar[str] = "calendar:todo_spawned"
    budget_per_user_day: ClassVar[int] = 200

    event_kind: Identifier | None = None
    packet_depth: Identifier | None = None
    lead_bucket: Identifier | None = None
    is_recurring: bool | None = None


class CalendarPacketDelivered(ServerEvent):
    """The starting-soon packet for one calendar occurrence reached the user."""

    event: ClassVar[str] = "calendar:packet_delivered"
    budget_per_user_day: ClassVar[int] = 200

    event_kind: Identifier | None = None
    packet_depth: Identifier | None = None
    lead_bucket: Identifier | None = None


class CalendarEventProposed(ServerEvent):
    """GAIA proposed a calendar event from mail for the user to confirm."""

    event: ClassVar[str] = "calendar:event_proposed"
    budget_per_user_day: ClassVar[int] = 100

    event_kind: Identifier | None = None
    source: Identifier | None = None


class CalendarEventConfirmed(ServerEvent):
    """The user confirmed a proposed calendar event."""

    event: ClassVar[str] = "calendar:event_confirmed"
    budget_per_user_day: ClassVar[int] = 100

    event_kind: Identifier | None = None
    source: Identifier | None = None
