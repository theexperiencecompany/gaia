"""What a meeting's briefing and reminder may say, and who counts as from outside."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.constants.meetings import (
    MEETING_BRIEF_MAX_WORDS,
    MEETING_PREP_KEY,
    MEETING_REMINDER_BODY,
    MEETING_REMINDER_KEY,
)
from app.models.external_ref_models import ExternalRefSource
from app.models.meeting_models import MeetingBrief
from app.models.task_models import TaskDocument
from app.services.tasks.jobs.meetings.prep import about_the_event, brief_problems, outsiders
from app.services.tasks.jobs.meetings.reading import Guest, Meeting
from app.services.tasks.jobs.meetings.reminder import reminder
from app.services.tasks.jobs.names import JobName, job_name_of
from app.utils.timezone import Timezone

pytestmark = pytest.mark.unit


def _people(*emails: str) -> list[Guest]:
    return [Guest("Someone", email) for email in emails]


@pytest.mark.parametrize(
    ("own", "outside"),
    [
        ("me@gaia.dev", ["alice@acme.com", "bo@gmail.com"]),
        ("me@GAIA.dev", ["alice@acme.com", "bo@gmail.com"]),
        # Two people on gmail.com share no company.
        ("me@gmail.com", ["raj@gaia.dev", "alice@acme.com", "bo@gmail.com"]),
        ('"me@work"@acme.com', ["raj@gaia.dev", "bo@gmail.com"]),
    ],
)
def test_who_is_from_outside_is_told_by_company(own: str, outside: list[str]) -> None:
    people = _people("raj@gaia.dev", "alice@acme.com", "bo@gmail.com")
    assert [person.email for person in outsiders(people, own_email=own)] == outside


@pytest.mark.parametrize(
    ("title", "place", "searches"),
    [
        (
            "Viewing: 12 Canal Row",
            "12 Canal Row, Leeds, West Yorkshire",
            [
                '"12 Canal Row"',
                '"West Yorkshire"',
                "viewing 12 canal row",
                "viewing OR canal OR row",
            ],
        ),
        (
            "Dentist",
            "Brightsmile Dental, 14 Harbour Street, Leeds LS1 4AB",
            ['"Brightsmile Dental"', '"14 Harbour Street"', "dentist"],
        ),
        # Its own marks and Gmail's words for a search never reach the search.
        (
            'Pick up "the" bike OR from:x',
            "",
            ["pick up the bike or from x", "pick OR bike OR from"],
        ),
        ("MRI", "Leeds", ["mri"]),
        ("...", "", []),
    ],
)
def test_mail_about_an_event_is_looked_for_by_its_place_and_its_title(
    title: str, place: str, searches: list[str]
) -> None:
    assert about_the_event(title, place) == searches


@pytest.mark.parametrize(
    ("message", "work", "problem"),
    [
        ("", "", "message is empty"),
        (
            "word " * (MEETING_BRIEF_MAX_WORDS + 1),
            "",
            f"message has {MEETING_BRIEF_MAX_WORDS + 1} words, over {MEETING_BRIEF_MAX_WORDS}",
        ),
        ("See https://acme.com/other", "", "the link https://acme.com/other is not in the facts"),
        (
            "Fine",
            "Make a deck",
            "the user asked for nothing beyond the briefing, so work is empty",
        ),
    ],
)
def test_a_briefing_that_does_not_hold_goes_back(message: str, work: str, problem: str) -> None:
    answer = MeetingBrief(message=message, work=work)
    assert brief_problems(answer, "https://acme.com", has_own_words=False) == [problem]


def test_a_briefing_that_holds_is_kept() -> None:
    answer = MeetingBrief(
        message="word " * (MEETING_BRIEF_MAX_WORDS - 1) + "https://acme.com", work="Make a deck"
    )
    assert brief_problems(answer, "- Acme (https://acme.com)", has_own_words=True) == []


@pytest.mark.parametrize(
    ("hour", "where", "said"),
    [
        (4, "", "Standup · 9:30 AM"),
        (7, "https://zoom.us/j/1", "Standup · 12:30 PM\nJoin: https://zoom.us/j/1"),
        (4, "Room 4", "Standup · 9:30 AM\nAt: Room 4"),
    ],
)
def test_a_reminder_is_on_the_users_clock(hour: int, where: str, said: str) -> None:
    starts = datetime(2027, 1, 7, hour, 0, tzinfo=UTC)
    zone = Timezone.parse_strict("Asia/Kolkata").tzinfo
    assert reminder(Meeting("e1", "Standup", starts, where, "", "", ()), zone) == said


@pytest.mark.parametrize(
    ("about", "job"),
    [
        (
            {"external_ref_source": ExternalRefSource.GMAIL_THREAD, "external_ref_id": "x"},
            JobName.MAIL_THREAD,
        ),
        (
            {"external_ref_source": ExternalRefSource.INBOX_DESK, "external_ref_id": "x"},
            JobName.INBOX_DESK,
        ),
        ({"external_ref_source": ExternalRefSource.APP_LEARNER, "external_ref_id": "x"}, None),
        ({"system_key": MEETING_PREP_KEY, "body": "in Hindi"}, JobName.MEETING_PREP),
        (
            {"system_key": MEETING_REMINDER_KEY, "body": MEETING_REMINDER_BODY},
            JobName.MEETING_REMINDER,
        ),
        ({"system_key": MEETING_REMINDER_KEY, "body": "in Hindi"}, None),
        ({"system_key": "briefing:daily"}, None),
        ({}, None),
    ],
)
def test_a_tasks_job_is_told_from_its_row(about: dict[str, object], job: JobName | None) -> None:
    task = TaskDocument.model_validate(
        {
            "id": "6a86d47d4d42eebf6a5670b3",
            "user_id": "u1",
            "title": "T",
            "assignee": "gaia",
            **about,
        }
    )
    assert job_name_of(task) is job
