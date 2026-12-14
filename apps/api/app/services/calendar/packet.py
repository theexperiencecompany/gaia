"""The starting-soon packet: one USER_TIMED notification per event occurrence."""

from dataclasses import dataclass
from datetime import datetime, tzinfo
import re
from typing import Literal

from app.constants.notifications import NotificationKind, ProactiveMessageClass
from app.db.repositories.users import user_repository
from app.models.notification.details_models import CalendarPacketNotification
from app.models.notification.notification_models import (
    NotificationContent,
    NotificationRequest,
    NotificationSourceEnum,
    notification_id,
)
from app.services.analytics_service import capture
from app.services.canvas_markdown import section_body
from app.services.notification_service import notification_service
from app.services.todos.todo_notifications import todo_redirect_action
from app.utils.timezone import Timezone
from shared.py.analytics import UserId
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.catalog.calendars import CalendarPacketDelivered
from shared.py.analytics.client import Dedupe
from shared.py.analytics.context import analytics_context, worker_context
from shared.py.wide_events import log

LeadBucket = Literal["late", "t10", "t24h"]
BRIEF_LINE_LIMIT = 5
_BRIEF_SECTIONS = ("Context", "Current State")
_KIND_RE = re.compile(r"^- Kind: ([^,]+), packet: (\S+),", re.MULTILINE)


def classification_from_canvas(canvas: str | None) -> tuple[str | None, str | None]:
    """Return the (kind, packet depth) the spawner recorded in the Event section, for analytics."""
    if not canvas:
        return None, None
    match = _KIND_RE.search(canvas)
    if match is None:
        return None, None
    return match.group(1).strip(), match.group(2).strip()


@dataclass(frozen=True)
class PacketContext:
    user_id: str
    todo_id: str | None
    event_id: str
    occurrence_key: str
    lead_bucket: LeadBucket
    title: str
    start_at: datetime
    end_at: datetime | None
    location: str | None
    join_url: str | None
    brief_lines: tuple[str, ...]
    event_kind: str | None = None
    packet_depth: str | None = None


def brief_lines_from_canvas(canvas: str | None, limit: int = BRIEF_LINE_LIMIT) -> tuple[str, ...]:
    """Return the prep brief's headline bullets: Context first, Current State as the fallback."""
    for heading in _BRIEF_SECTIONS:
        body = section_body(canvas, heading)
        if not body:
            continue
        lines = tuple(
            line[2:].strip()
            for line in body.splitlines()
            if line.startswith("- ") and line[2:].strip()
        )
        if lines:
            return lines[:limit]
    return ()


async def deliver_calendar_packet(ctx: PacketContext) -> None:
    """Send the packet once per occurrence; a retry reuses its notification id and says nothing."""
    tz = await _user_tz(ctx.user_id)
    start_label = _label(ctx.start_at, tz)
    title = (
        f"{ctx.title} (late packet) starts {start_label}"
        if ctx.lead_bucket == "late"
        else f"{ctx.title} starts {start_label}"
    )
    body_lines: list[str] = []
    if ctx.end_at is not None:
        body_lines.append(f"Ends {_label(ctx.end_at, tz)}")
    if ctx.location and ctx.location != ctx.join_url:
        body_lines.append(ctx.location)
    if ctx.join_url:
        body_lines.append(f"Join: {ctx.join_url}")
    body_lines.extend(f"- {line}" for line in ctx.brief_lines)
    await notification_service.notify(
        NotificationRequest(
            id=notification_id(ctx.user_id, "calendar_packet", ctx.event_id, ctx.occurrence_key),
            user_id=ctx.user_id,
            source=NotificationSourceEnum.AI_CALENDAR_EVENT,
            message_class=ProactiveMessageClass.USER_TIMED,
            content=NotificationContent(
                title=title,
                body="\n".join(body_lines),
                actions=[todo_redirect_action("View todo", ctx.todo_id)] if ctx.todo_id else None,
            ),
            details=CalendarPacketNotification(
                kind=NotificationKind.CALENDAR_PACKET,
                todo_id=ctx.todo_id,
                event_id=ctx.event_id,
                lead_bucket=ctx.lead_bucket,
            ),
        )
    )
    with analytics_context(worker_context(Trigger.INTEGRATION_TRIGGER)):
        capture(
            UserId(ctx.user_id),
            CalendarPacketDelivered(
                event_kind=ctx.event_kind,
                packet_depth=ctx.packet_depth,
                lead_bucket=ctx.lead_bucket,
            ),
            dedupe=Dedupe(key=ctx.occurrence_key, occurred_at=ctx.start_at),
        )
    log.set(
        calendar_packet={
            "event_id": ctx.event_id,
            "lead_bucket": ctx.lead_bucket,
            "todo_id": ctx.todo_id,
        }
    )
    log.info("calendar.packet_delivered", event_id=ctx.event_id, lead_bucket=ctx.lead_bucket)


async def _user_tz(user_id: str) -> tzinfo | None:
    user = await user_repository.get(user_id)
    if user is None or not user.timezone:
        return None
    return Timezone.parse_strict(user.timezone).tzinfo


def _label(at: datetime, tz: tzinfo | None) -> str:
    local = at.astimezone(tz) if tz is not None else at
    return local.strftime("%a %H:%M")
