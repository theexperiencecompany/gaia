"""Probe: one real-world occurrence reported by two calendars runs a workflow once.

Rule triggers.one_run_per_occurrence. The real calendar handler keys the same meeting from two calendars
alike (and a rescheduled start differently); the real Redis claim lets one workflow run take it.
Run: copy into apps/api/tests/e2e/ and run under test-services.sh exec.
"""

import pytest

from app.services.triggers import base
from app.services.triggers.handlers.calendar import STARTING_SOON_EVENT, CalendarTriggerHandler

pytestmark = pytest.mark.e2e


def _event(event_id: str, start: str, calendar: str) -> dict[str, object]:
    return {
        "id": event_id,
        "event_id": event_id,
        "start_time": start,
        "calendar_id": calendar,
        "summary": "Planning",
    }


@pytest.mark.usefixtures("real_redis")
async def test_one_meeting_on_two_calendars_runs_a_workflow_once_and_a_reschedule_again() -> None:
    handler = CalendarTriggerHandler()
    keys = [
        handler.occurrence_key(STARTING_SOON_EVENT, _event("ev1", "2026-12-20T10:00:00Z", cal))
        for cal in ("work", "personal")
    ]
    moved = handler.occurrence_key(
        STARTING_SOON_EVENT, _event("ev1", "2026-12-20T11:00:00Z", "work")
    )
    claims = [await base._claim_occurrence("wf-1", key) for key in (*keys, moved)]
    print(
        f"\nkeys={keys + [moved]}\nclaims (calendar work, calendar personal, rescheduled)={claims}"
    )
    assert keys[0] == keys[1]
    assert claims == [True, False, True]
