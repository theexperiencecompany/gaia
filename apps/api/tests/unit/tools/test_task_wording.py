"""A task as GAIA's tools show it to the model: only what it has, on the user's own clock."""

from datetime import UTC, date, datetime, time
from typing import Any

from app.agents.tools.task_wording import show_match, show_row, show_task
from app.db.vector.task_vectors import TaskMatch
from app.schemas.tasks import TaskDetailResponse

KOLKATA = "Asia/Kolkata"
NOON = datetime(2027, 1, 5, 6, 30, tzinfo=UTC)
ID = "6812f0b3c9a14e2b7d5a9b01"
FOLDER = "/workspace/gaia-tasks/visa-7d5a9b01"


def _task(**fields: object) -> TaskDetailResponse:
    given: dict[str, Any] = {
        "id": ID,
        "title": "Visa",
        "assignee": "gaia",
        "state": "on_demand",
        "needs": None,
        "priority": "none",
        "is_reminder": False,
        "is_repeating": False,
        "delivery": None,
        "flags": [],
        "triggers": [],
        "apps": [],
        "progress": {"done": 0, "total": 0},
        "run_count": 0,
        "created_at": NOON,
        "checklist": [],
        "subtasks": [],
        "related": [],
        "notes": [],
        "reads_only_from_apps": False,
        "is_published": False,
        "is_inbox": False,
    }
    return TaskDetailResponse.model_validate({**given, **fields})


WATCH = {
    "sentence": "tell me when a slot opens",
    "template": "state",
    "source": {"rung": "page", "label": "Slots"},
    "condition": {},
    "every_minutes": 60,
}


def test_a_task_with_nothing_beyond_its_title_is_a_few_words() -> None:
    row = {"id": ID, "title": "Visa", "assignee": "gaia", "state": "on_demand", "folder": FOLDER}
    assert show_row(_task(), KOLKATA) == row
    assert show_task(_task(), KOLKATA) == {**row, "notes": []}


def test_the_users_own_task_names_no_folder_unless_gaia_left_notes_there() -> None:
    own = _task(assignee="user", state="open", body="Bring the passport")
    row = {"id": ID, "title": "Visa", "assignee": "user", "state": "open"}
    assert show_row(own, KOLKATA) == row
    assert show_task(own, KOLKATA) == {**row, "details": "Bring the passport"}
    note = {"kind": "canvas", "body": "x", "updated_at": NOON}
    handed_over = own.model_copy(update={"notes": _task(notes=[note]).notes})
    assert show_task(handed_over, KOLKATA) == {
        **row,
        "details": "Bring the passport",
        "notes": ["canvas.md"],
        "folder": FOLDER,
    }


def test_everything_a_task_has_is_shown_on_the_users_clock() -> None:
    task = _task(
        body="Check the site",
        state="waiting",
        needs="approval",
        priority="high",
        due_on=date(2027, 1, 9),
        due_time=time(17, 0),
        flags=["action_needed"],
        waiting_for="the embassy",
        delivery="silent",
        triggers=[
            {
                "id": "t1",
                "kind": "at",
                "set_by": "gaia",
                "status": "active",
                "run_at": NOON,
                "next_fire_at": NOON,
                "fire_count": 0,
            },
            {
                "id": "t2",
                "kind": "watch",
                "set_by": "user",
                "status": "active",
                "fire_count": 0,
                "watch": WATCH,
            },
        ],
        apps=[
            {"integration_id": "gmail", "name": "Gmail", "is_connected": True, "is_expired": False},
            {"integration_id": "slack", "name": "Slack", "is_connected": False, "is_expired": True},
        ],
        progress={"done": 1, "total": 3},
        latest_run={
            "id": "r",
            "status": "failed",
            "started_at": NOON,
            "summary": "The site was down.",
        },
        failure={
            "run_id": "r",
            "at": NOON,
            "why": "The site was down.",
            "after": "tries_again",
            "after_at": NOON,
            "may_be_half_done": False,
            "is_unseen": True,
        },
        checklist=[{"id": "l", "title": "Photos", "completed": True}],
        related=[{"id": "6812f0b3c9a14e2b7d5a9b02", "title": "Passport"}],
        ask={
            "kind": "approval",
            "group": "decide",
            "id": "a",
            "happened": "A slot is free.",
            "prompt": "Book the slot?",
            "choices": [],
        },
        notes=[
            {"kind": "canvas", "body": "x", "updated_at": NOON},
            {"kind": "activity", "body": "y", "updated_at": NOON},
        ],
    )
    noon_there = "2027-01-05T12:00+05:30"
    assert show_task(task, KOLKATA) == {
        "id": ID,
        "title": "Visa",
        "assignee": "gaia",
        "state": "waiting",
        "needs": "approval",
        "priority": "high",
        "due_on": "2027-01-09",
        "due_time": "17:00:00",
        "flags": ["action_needed"],
        "waiting_for": "the embassy",
        "starts": [
            {
                "id": "t1",
                "kind": "at",
                "set_by": "gaia",
                "status": "active",
                "run_at": noon_there,
                "next_fire_at": noon_there,
            },
            {
                "id": "t2",
                "kind": "watch",
                "set_by": "user",
                "status": "active",
                "watch": "tell me when a slot opens",
            },
        ],
        "apps": [{"id": "gmail", "connected": True}, {"id": "slack", "connected": False}],
        "steps_done": "1 of 3",
        "last_run": {
            "status": "failed",
            "started_at": noon_there,
            "summary": "The site was down.",
        },
        "did_not_work": {
            "why": "The site was down.",
            "after": "tries_again",
            "after_at": noon_there,
        },
        "folder": FOLDER,
        "details": "Check the site",
        "checklist": [{"id": "l", "title": "Photos", "completed": True}],
        "builds_on": [{"id": "6812f0b3c9a14e2b7d5a9b02", "title": "Passport"}],
        "asking_the_user": "A slot is free. Book the slot?",
        "tells_the_user": "silent",
        "notes": ["canvas.md", "activity.md"],
    }


def test_a_subtask_is_a_line_under_its_task() -> None:
    run = {
        "id": "r",
        "status": "success",
        "started_at": NOON,
        "summary": "",
    }
    child = _task(title="Photos", assignee="user", state="done", completed_at=NOON, latest_run=run)
    row = {
        "id": ID,
        "title": "Photos",
        "assignee": "user",
        "state": "done",
        "completed_at": "2027-01-05T12:00+05:30",
        "last_run": {"status": "success", "started_at": "2027-01-05T12:00+05:30"},
    }
    assert show_row(child, KOLKATA) == row
    assert show_task(_task(subtasks=[child]), KOLKATA)["subtasks"] == [row]


def test_a_task_a_search_found_says_where_its_notes_are() -> None:
    match = TaskMatch(task_id=ID, title="Visa", score=0.9, snippet="slots", is_done=False)
    assert show_match(match) == {**match, "folder": FOLDER}
