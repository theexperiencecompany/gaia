"""Sandbox run events: start the task that launched the run with the raw event.

Dumb pipe. The run's token already names the run, so the body is never trusted
for identity and never interpreted: it rides along verbatim as the trigger
payload, and the task's run it starts reads it and decides what to tell the user.
"""

from datetime import UTC, datetime
import json
from typing import Final

from pydantic import BaseModel

from app.constants.execute import LAB_EVENT_MAX_RAW_BYTES
from app.decorators.entitlements import SubscriptionRequiredException
from app.services.agent_lab.lab_runs import LabAccess, lab_access, run_id_of, run_triggers
from app.services.tasks.engine.arriving import Pace, receive
from app.utils.errors import AppError
from shared.py.ids import new_object_id
from shared.py.wide_events import log

#: Kind recorded when a body names neither ``kind`` nor ``hook_event_name``.
UNNAMED_EVENT_KIND: Final[str] = "event"


class LabEventReceipt(BaseModel):
    """Where one accepted event was filed."""

    task_id: str
    kind: str


def _bounded(body: dict[str, object]) -> dict[str, object]:
    """Return body, or its JSON head with the original size when it is past the cap."""
    encoded = json.dumps(body).encode()
    if len(encoded) <= LAB_EVENT_MAX_RAW_BYTES:
        return body
    log.warning("lab_event body truncated", original_bytes=len(encoded))
    head = encoded[:LAB_EVENT_MAX_RAW_BYTES].decode()
    return {"truncated_from_bytes": len(encoded), "head": head}


def lab_event_kind(body: dict[str, object]) -> str:
    """Name the event for logs: the plugin's kind, else Claude's hook event name."""
    for key in ("kind", "hook_event_name"):
        value = body.get(key)
        if isinstance(value, str) and value:
            return value
    return UNNAMED_EVENT_KIND


async def record_lab_event(
    run_id: str, *, user_id: str, body: dict[str, object]
) -> LabEventReceipt:
    """Start the task that hears run_id with body attached; fails loud on misuse."""
    access = await lab_access(user_id)
    if access == LabAccess.NOT_PAID:
        raise SubscriptionRequiredException()
    if access == LabAccess.FLAG_OFF:
        raise AppError(
            message="agent lab is disabled for this user",
            why="the AGENT_LAB flag was revoked after the token was minted",
            fix="re-enable the flag, then start a fresh lab run for a live token",
            status_code=403,
            code="agent_lab_disabled",
        )
    hears = next((t for t in await run_triggers(user_id) if run_id_of(t) == run_id), None)
    if hears is None:
        raise AppError(
            message="no open task is listening to this sandbox run",
            why=f"nothing hears run {run_id}; its task is finished or never listened",
            fix="launch the run with bash task_id so its task listens to it",
            status_code=404,
            code="agent_lab_run_unknown",
        )
    kind = lab_event_kind(body)
    await receive(
        hears,
        new_object_id(),
        {"kind": kind, "event": _bounded(body)},
        datetime.now(UTC),
        Pace(is_urgent=True),
    )
    return LabEventReceipt(task_id=hears.task_id, kind=kind)
