"""The bench's Google Calendar behaves as Google's does, and GAIA's own tools run over it unchanged."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
import uuid
from zoneinfo import ZoneInfo

from langchain_core.runnables.config import RunnableConfig
import pytest
from scripts.evals.core import fake_calendar
from scripts.evals.core.fake_calendar import CALENDAR, TIMEZONE, calendars_of, project_events

from app.agents.tools.integrations import calendar_tool
from app.db.repositories.calendar import calendar_repository
from app.services import calendar_service
from app.utils.errors import AppError

ZONE = ZoneInfo(TIMEZONE)
PERSONAL = "personal0c1d@group.calendar.google.com"


@pytest.fixture(autouse=True)
def _answers_as_google() -> Iterator[None]:
    with (
        patch.object(calendar_service, "proxy_request", fake_calendar._proxied),
        patch.object(calendar_tool, "proxy_request_sync", fake_calendar.answer_rest),
        patch.object(calendar_tool, "current_stream_writer", return_value=MagicMock()),
        patch.object(calendar_service, "announce_calendar_changed", AsyncMock()),
        patch.object(calendar_repository, "get_for_user", AsyncMock(return_value=None)),
        patch.object(calendar_repository, "repair_selected_calendars", AsyncMock()),
    ):
        yield


@pytest.fixture
def user_id() -> str:
    return uuid.uuid4().hex


async def _call(user_id: str, name: str, **arguments: object) -> dict[str, Any]:
    config = RunnableConfig(configurable={"user_id": user_id})
    tool = CALENDAR.tool(f"GOOGLECALENDAR_{name}")
    return json.loads(await tool.ainvoke(arguments, config=config))


def _at(day: int, clock: str) -> str:
    """Return an instant some days from today by the user's clock."""
    date = (datetime.now(ZONE) + timedelta(days=day)).date()
    return datetime.fromisoformat(f"{date}T{clock}").replace(tzinfo=ZONE).isoformat()


def _titles(events: list[dict[str, Any]]) -> list[str]:
    return [event["summary"] for event in events]


async def test_gaias_own_read_covers_every_calendar_in_order(user_id: str) -> None:
    read = await _call(
        user_id, "CUSTOM_FETCH_EVENTS", time_min=_at(1, "00:00"), time_max=_at(2, "00:00")
    )

    assert _titles(read["data"]["calendar_fetch_data"]) == [
        "Team standup",
        "Focus time",
        "Design review",
        "Cloud vendor pitch",
        "1:1 with Dana",
        "Budget sync",
        "Dentist",
    ]


@pytest.mark.parametrize(
    ("query", "found"),
    [
        ("dana", 2 + 14),
        ("priya design", 1),
        ("cafe luna", 1),
        ("berlin", 1),
        ("checkout", 1),
        ("nobody", 0),
    ],
)
async def test_a_search_reads_titles_places_notes_and_people(
    user_id: str, query: str, found: int
) -> None:
    page = await _call(
        user_id,
        "EVENTS_LIST",
        q=query,
        timeMin=_at(-7, "00:00"),
        timeMax=_at(7, "00:00"),
        singleEvents=True,
    )

    assert len(page["data"]["items"]) == found


async def test_time_is_free_around_what_the_user_attends(user_id: str) -> None:
    """The declined pitch and the free block take no time; each calendar answers for itself."""
    asked = await _call(
        user_id,
        "FIND_FREE_SLOTS",
        items=["primary", PERSONAL, "nobody@example.com"],
        time_min=_at(1, "12:00"),
        time_max=_at(1, "18:00"),
        timezone=TIMEZONE,
    )
    answers = asked["data"]["calendars"]

    assert answers["primary"]["busy"] == [{"start": _at(1, "15:30"), "end": _at(1, "17:00")}]
    assert answers["primary"]["free"] == [
        {"start": _at(1, "12:00"), "end": _at(1, "15:30")},
        {"start": _at(1, "17:00"), "end": _at(1, "18:00")},
    ]
    assert answers[PERSONAL]["busy"] == [{"start": _at(1, "16:30"), "end": _at(1, "17:15")}]
    assert answers["nobody@example.com"]["errors"]


async def test_a_new_start_past_the_old_end_is_refused_as_google_refuses_it(user_id: str) -> None:
    moved = await _call(
        user_id, "PATCH_EVENT", calendar_id="primary", event_id="dana", start_time=_at(1, "17:30")
    )

    assert moved["successful"] is False
    assert "time range is empty" in moved["error"]
    assert project_events(user_id, [{"title": "1:1 with Dana", "starts": ""}]) == [
        {"title": "1:1 with Dana", "starts": "+1 15:30"}
    ]


async def test_a_repeating_event_without_a_zone_is_refused(user_id: str) -> None:
    edges: dict[str, object] = {
        "start": {"dateTime": _at(3, "08:00"), "timeZone": None},
        "end": {"dateTime": _at(3, "08:15"), "timeZone": None},
    }
    with pytest.raises(AppError, match="Missing time zone"):
        calendars_of(user_id).named("primary").patch("standup", edges)


async def test_a_guest_list_given_replaces_the_one_there(user_id: str) -> None:
    await _call(
        user_id, "PATCH_EVENT", calendar_id="primary", event_id="lunch", attendees=["priya@x.io"]
    )

    assert project_events(user_id, [{"title": "Lunch", "guests": {}}]) == [
        {"title": "Lunch", "guests": {"priya@x.io": "needsAction"}}
    ]


async def test_an_answer_changes_only_the_users_own(user_id: str) -> None:
    await _call(
        user_id, "PATCH_EVENT", calendar_id="primary", event_id="design", rsvp_response="declined"
    )

    read = await _call(user_id, "EVENTS_GET", calendar_id="primary", event_id="design")
    answers = {guest["email"]: guest["responseStatus"] for guest in read["data"]["attendees"]}
    assert answers == {
        "priya.shah@northwind.io": "accepted",
        "user@gaia.local": "declined",
        "marcus.lee@acme-corp.com": "tentative",
    }


async def test_one_day_of_a_repeating_event_goes_and_the_series_stays(user_id: str) -> None:
    window = {
        "timeMin": _at(1, "00:00"),
        "timeMax": _at(3, "00:00"),
        "q": "standup",
        "singleEvents": True,
    }
    kept = {"title": "standup", "count": 1, "days": {0: True, 1: True, 2: True}}
    assert project_events(user_id, [kept]) == [kept]
    tomorrow, after = (await _call(user_id, "EVENTS_LIST", **window))["data"]["items"]

    await _call(user_id, "CUSTOM_DELETE_EVENT", events=[{"event_id": tomorrow["id"]}])

    left = (await _call(user_id, "EVENTS_LIST", **window))["data"]["items"]
    assert [event["id"] for event in left] == [after["id"]]
    skipped = {"title": "standup", "repeats": "DAILY", "days": {0: True, 1: False, 2: True}}
    assert project_events(user_id, [skipped]) == [skipped]


async def test_a_day_taken_out_of_the_rule_does_not_take_place(user_id: str) -> None:
    [today] = await _standups(user_id, 0, 1, singleEvents=True)
    tomorrow = datetime.fromisoformat(_at(1, "09:00"))
    lines = ["RRULE:FREQ=DAILY", f"EXDATE:{tomorrow.astimezone(UTC):%Y%m%dT%H%M%SZ}"]
    calendars_of(user_id).all[0].events["standup"]["recurrence"] = lines

    assert await _standups(user_id, 1, 2, singleEvents=True) == []
    assert _titles(await _standups(user_id, 2, 3, singleEvents=True)) == [today["summary"]]


@pytest.mark.parametrize(
    ("lines", "listed"),
    [
        (["RRULE:FREQ=DAILY;UNTIL=20260309T130000Z"], [6, 7, 8, 9]),
        (["RRULE:FREQ=DAILY;COUNT=4", "EXDATE;VALUE=DATE:20260307"], [6, 8, 9]),
        (["RRULE:FREQ=DAILY;COUNT=2", "RDATE;TZID=America/New_York:20260309T090000"], [6, 7, 9]),
        (["RRULE:FREQ=DAILY;COUNT=4", "EXDATE;TZID=UTC:20260307T130000,20260308T130000"], [6, 9]),
    ],
    ids=["until", "a-day-out", "a-day-more", "two-times-out"],
)
def test_every_line_of_a_recurrence_counts_on_the_events_own_clock(
    lines: list[str], listed: list[int]
) -> None:
    """New York's clocks change on March 8, 2026: a meeting at 13:00 UTC stays at 13:00 UTC."""
    starts = datetime(2026, 3, 6, 13)
    utc = ZoneInfo("UTC")
    expected = [starts.replace(day=day) for day in listed]
    assert list(fake_calendar._occurrences(lines, starts, utc)) == expected


async def test_a_series_kept_in_another_zone_is_listed_by_that_zones_clock(user_id: str) -> None:
    calendar = calendars_of(user_id).all[0]
    edges = [{"dateTime": f"2026-03-06T{hour}:00:00Z", "timeZone": "UTC"} for hour in (13, 14)]
    event: dict[str, object] = {"id": "x", "start": edges[0], "end": edges[1]}
    event["recurrence"] = ["RRULE:FREQ=DAILY"]
    listed = calendar._instances(event, datetime(2026, 3, 10, tzinfo=UTC))
    assert [calendar.moment(one["start"]).astimezone(UTC).hour for one in listed] == [13] * 4


@pytest.mark.parametrize(
    ("rule", "days"),
    [
        ("FREQ=WEEKLY", 7),
        ("FREQ=WEEKLY;INTERVAL=2", 14),
        ("FREQ=WEEKLY;BYDAY=MO,TU", None),
        (None, None),
    ],
)
async def test_the_days_between_two_times_of_an_event_tell_how_often_it_repeats(
    user_id: str, rule: str | None, days: int | None
) -> None:
    lunch = calendars_of(user_id).all[0].events["lunch"]
    lunch["recurrence"] = [f"RRULE:{rule}"] if rule else []
    [found] = project_events(user_id, [{"title": "Lunch", "every_days": 7}])
    assert found["every_days"] == days


async def _standups(user_id: str, first: int, last: int, **asked: object) -> list[dict[str, Any]]:
    """List the standups from the start of one day to the start of another, days counted from today."""
    window = {"timeMin": _at(first, "00:00"), "timeMax": _at(last, "00:00"), "q": "standup"}
    return (await _call(user_id, "EVENTS_LIST", **window, **asked))["data"]["items"]


async def test_one_day_moved_to_another_is_read_where_it_went(user_id: str) -> None:
    [moved] = await _standups(user_id, 3, 4, singleEvents=True)
    await _call(
        user_id,
        "PATCH_EVENT",
        event_id=moved["id"],
        start_time=_at(1, "17:30"),
        end_time=_at(1, "17:45"),
    )

    tomorrow = await _standups(user_id, 1, 2, singleEvents=True)
    assert [event["start"]["dateTime"] for event in tomorrow] == [_at(1, "09:00"), _at(1, "17:30")]
    assert await _standups(user_id, 3, 4, singleEvents=True) == []


async def test_a_series_is_listed_once_unless_its_days_are_asked_for(user_id: str) -> None:
    [_, tomorrow, after] = await _standups(user_id, 0, 3, singleEvents=True)
    await _call(user_id, "DELETE_EVENT", event_id=tomorrow["id"])
    await _call(user_id, "PATCH_EVENT", event_id=after["id"], summary="Long standup")

    listed = await _standups(user_id, 0, 3)
    everything = await _call(
        user_id, "EVENTS_LIST", timeMin=_at(1, "00:00"), timeMax=_at(2, "00:00")
    )

    assert [event["id"] for event in listed] == ["standup", after["id"]]
    assert {"status": "cancelled", "id": tomorrow["id"]}.items() <= (
        everything["data"]["items"][-1].items()
    )
    assert (await _call(user_id, "EVENTS_LIST", orderBy="startTime"))["successful"] is False


async def test_a_series_that_goes_takes_its_changed_days_with_it(user_id: str) -> None:
    [tomorrow] = await _standups(user_id, 1, 2, singleEvents=True)
    await _call(user_id, "PATCH_EVENT", event_id=tomorrow["id"], summary="Long standup")
    await _call(user_id, "DELETE_EVENT", event_id="standup")

    assert await _standups(user_id, 0, 9, singleEvents=True) == []
    assert project_events(user_id, [{"title": "standup", "count": 0}])[0]["count"] == 0


async def test_replacing_one_day_of_a_series_changes_that_day_only(user_id: str) -> None:
    [tomorrow] = await _standups(user_id, 1, 2, singleEvents=True)
    await _call(
        user_id,
        "UPDATE_EVENT",
        event_id=tomorrow["id"],
        summary="Late standup",
        start_datetime=_at(1, "10:00"),
        timezone=TIMEZONE,
    )

    assert _titles(await _standups(user_id, 0, 3, singleEvents=True)) == [
        "Team standup",
        "Late standup",
        "Team standup",
    ]


@pytest.mark.parametrize("named", [{}, {"timezone": TIMEZONE}])
async def test_a_hosted_write_reads_a_bare_time_in_the_zone_it_names_or_utc(
    user_id: str, named: dict[str, str]
) -> None:
    clock = f"{datetime.now(ZONE).date() + timedelta(days=1)}T13:00:00"
    zone = ZoneInfo(named.get("timezone", "UTC"))
    made = await _call(user_id, "CREATE_EVENT", summary="Deck", start_datetime=clock, **named)
    patched = await _call(
        user_id,
        "PATCH_EVENT",
        event_id="dana",
        start_time=clock,
        end_time=clock.replace("T13", "T14"),
        **named,
    )

    for event in (made["data"]["response_data"], patched["data"]):
        begins = datetime.fromisoformat(event["start"]["dateTime"])
        assert begins == datetime.fromisoformat(clock).replace(tzinfo=zone)


@pytest.mark.parametrize(
    ("asked", "guests"),
    [({}, {"user@gaia.local": "needsAction"}), ({"exclude_organizer": True}, {})],
)
async def test_a_hosted_create_puts_the_organizer_on_the_guest_list(
    user_id: str, asked: dict[str, bool], guests: dict[str, str]
) -> None:
    await _call(user_id, "CREATE_EVENT", summary="Deck", start_datetime=_at(1, "13:00"), **asked)

    assert project_events(user_id, [{"title": "Deck", "guests": {}, "invited": []}]) == [
        {"title": "Deck", "guests": guests, "invited": []}
    ]


async def test_an_all_day_event_moved_by_dates_stays_all_day(user_id: str) -> None:
    first, last = _at(10, "00:00")[:10], _at(12, "00:00")[:10]
    moved = await _call(user_id, "PATCH_EVENT", event_id="offsite", start_time=first, end_time=last)
    half = await _call(user_id, "PATCH_EVENT", event_id="offsite", start_time=_at(10, "09:00"))

    event = moved["data"]
    assert (event["start"], event["end"]) == ({"date": first}, {"date": last})
    assert half["successful"] is False


async def test_gaias_own_create_and_repeat_write_what_a_read_returns(user_id: str) -> None:
    created = await _call(
        user_id,
        "CUSTOM_CREATE_EVENT",
        events=[
            {"summary": "Gym", "start_datetime": _at(3, "07:00"), "end_datetime": _at(3, "08:00")}
        ],
    )
    [event] = created["data"]["created_events"]
    await _call(
        user_id,
        "CUSTOM_ADD_RECURRENCE",
        event_id=event["event_id"],
        frequency="WEEKLY",
        by_day=["TU"],
    )

    assert project_events(
        user_id, [{"title": "gym", "count": 0, "starts": "", "minutes": 0, "repeats": "BYDAY=TU"}]
    ) == [{"title": "gym", "count": 1, "starts": "+3 07:00", "minutes": 60, "repeats": "BYDAY=TU"}]


async def test_a_calendar_the_user_only_reads_takes_no_event(user_id: str) -> None:
    refused = await _call(
        user_id,
        "CREATE_EVENT",
        calendar_id="en.usa#holiday@group.v.calendar.google.com",
        summary="Mine",
        start_datetime=_at(1, "09:00"),
    )

    assert refused["successful"] is False
    assert "writer access" in refused["error"]


async def test_an_event_that_is_gone_is_an_answer_to_gaias_read(user_id: str) -> None:
    read = await _call(
        user_id, "CUSTOM_GET_EVENT", events=[{"event_id": "design"}, {"event_id": "x"}]
    )

    assert [found["event_id"] for found in read["data"]["events"]] == ["design"]
    assert [gone["event_id"] for gone in read["data"]["not_found"]] == ["x"]
