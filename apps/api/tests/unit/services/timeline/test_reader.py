"""The exact text a timeline is read as: the lines, the folding, and every limit on how much is said."""

from collections.abc import Generator, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
import time_machine

from app.constants.timeline import Kind, Result, Who, Why
from app.db.repositories.timeline_entries import TimelineCount, TimelineFilter, UsualGap
from app.models.timeline_models import TimelineEntry
from app.services.timeline import reader
from app.utils.timezone import Timezone

USER = "507f1f77bcf86cd799439011"
#: 15:30 in Kolkata, so a UTC clock anywhere shows.
NOW = datetime(2026, 12, 28, 10, tzinfo=UTC)
ZONE = Timezone.parse_strict("Asia/Kolkata")
SINCE = NOW - timedelta(days=1)
ASKED = TimelineFilter(since=SINCE)
MINUTE = timedelta(minutes=1)


@pytest.fixture(autouse=True)
def _at_half_past_three() -> Iterator[None]:
    with time_machine.travel(NOW, tick=False):
        yield


def _entry(number: int = 1, /, **changes: object) -> TimelineEntry:
    return TimelineEntry.model_validate(
        {
            "id": number,
            "user_id": USER,
            "at": NOW - MINUTE * number,
            "what": "workflow.ran",
            "who": Who.SCHEDULE,
            "on_id": f"w{number}",
            "on_name": "Report",
            "result": Result.DONE,
            "key": f"k{number}",
            **changes,
        }
    )


@contextmanager
def _stored(**reads: object) -> Generator[dict[str, AsyncMock]]:
    answers: dict[str, object] = {
        "list_problems": [],
        "list_open": [],
        "usual_gaps": [],
        "count_asked": [],
        **reads,
    }
    mocks = {name: AsyncMock(return_value=answer) for name, answer in answers.items()}
    with patch.multiple(reader.timeline_entries_repository, **mocks):
        yield mocks


@pytest.mark.parametrize(
    ("changes", "said"),
    [
        ({}, 'e1 15:29 workflow.ran "Report" done by schedule'),
        ({"on_name": None}, "e1 15:29 workflow.ran done by schedule"),
        ({"at": NOW - timedelta(days=1)}, 'e1 Dec 27 15:30 workflow.ran "Report" done by schedule'),
        # Yesterday in Kolkata, though today in UTC.
        (
            {"at": datetime(2026, 12, 27, 18, 29, tzinfo=UTC)},
            'e1 Dec 27 23:59 workflow.ran "Report" done by schedule',
        ),
        (
            {"at": datetime(2026, 12, 27, 18, 30, tzinfo=UTC)},
            'e1 00:00 workflow.ran "Report" done by schedule',
        ),
        (
            {"result": Result.REFUSED, "why": Why.NOT_CONNECTED, "tries": 2},
            'e1 15:29 workflow.ran "Report" REFUSED not_connected by schedule (2 tries)',
        ),
        (
            {
                "result": Result.FAILED,
                "details": {"code": "E1", "message": "token=abc", "about": {"app": "gmail"}},
            },
            'e1 15:29 workflow.ran "Report" FAILED by schedule (E1: token=[hidden])',
        ),
        (
            {"result": Result.FAILED, "details": {"about": {"app": "gmail"}}},
            'e1 15:29 workflow.ran "Report" FAILED by schedule ({"app": "gmail"})',
        ),
        (
            {"details": {"about": {"steps": 2}}},
            'e1 15:29 workflow.ran "Report" done by schedule',
        ),
        (
            {"result": Result.OPEN, "at": NOW - timedelta(seconds=59)},
            'e1 15:29 workflow.ran "Report" OPEN by schedule (open for 59s)',
        ),
        (
            {"result": Result.OPEN, "at": NOW - timedelta(seconds=60)},
            'e1 15:29 workflow.ran "Report" OPEN by schedule (open for 1m)',
        ),
        (
            {"result": Result.MISSED, "due_at": NOW - timedelta(hours=2)},
            'e1 15:29 workflow.ran "Report" MISSED by schedule (was due 13:30)',
        ),
        (
            {"due_at": NOW - MINUTE * 6},
            'e1 15:29 workflow.ran "Report" done by schedule',
        ),
        (
            {"due_at": NOW - MINUTE * 7},
            'e1 15:29 workflow.ran "Report" done by schedule (6m late)',
        ),
        (
            {
                "what": "todo.changed",
                "details": {
                    "values": {
                        "due": {"to": "Friday"},
                        "title": {"from": "a", "to": "b"},
                        "tags": {"from": ["ü"]},
                    },
                    "changed": ["notes", "canvas"],
                },
            },
            'e1 15:29 todo.changed "Report" done by schedule (due=Friday; title a -> b; tags ["ü"] ->'
            " none; notes, canvas edited)",
        ),
        ({"on_name": "x" * 60}, f'e1 15:29 workflow.ran "{"x" * 60}" done by schedule'),
        ({"on_name": "x" * 61}, f'e1 15:29 workflow.ran "{"x" * 57}..." done by schedule'),
    ],
)
def test_one_entry_reads_as_one_line(changes: dict[str, object], said: str) -> None:
    assert reader.line(_entry(1, **changes), ZONE, NOW) == said


def test_today_is_the_users_own_day() -> None:
    # Both are Dec 28 in Kolkata and Dec 27 in UTC.
    just_now = datetime(2026, 12, 27, 21, tzinfo=UTC)
    assert reader.line(_entry(1, at=just_now), ZONE, just_now).startswith("e1 02:30 ")


def test_two_things_together_are_already_more_than_one() -> None:
    assert reader.line(_entry(1), ZONE, NOW, things=2).endswith(
        "(2 of these together, this is one)"
    )


async def test_a_list_says_how_long_the_unfinished_has_been_open() -> None:
    with _stored(list_asked=[_entry(5, result=Result.OPEN)]):
        assert (await reader.listed(USER, ASKED, ZONE)).endswith("(open for 5m)")


async def test_the_same_thing_again_is_one_line_with_the_count_of_all() -> None:
    entries = [_entry(1, on_id="w"), _entry(2, on_id="w", details={"folded": 4}), _entry(3)]
    with _stored(list_asked=entries) as reads:
        said = await reader.listed(USER, ASKED, ZONE)
    reads["list_asked"].assert_awaited_once_with(USER, ASKED, limit=300)
    assert said == (
        'e1 15:29 workflow.ran "Report" done by schedule (5 times, this is the last)\n'
        'e3 15:27 workflow.ran "Report" done by schedule'
    )


@pytest.mark.parametrize(
    ("count", "cause", "lines"),
    [(3, "ask:1", 4), (4, "ask:1", 2), (4, None, 5)],
    ids=["three are listed", "four from one cause are one", "four of no known cause are listed"],
)
async def test_many_things_that_met_one_fate_together_are_one_line_in_its_place(
    count: int, cause: str | None, lines: int
) -> None:
    batch = [_entry(n + 2, cause=cause, on_id=f"b{n}") for n in range(count)]
    batch[1] = batch[1].model_copy(update={"details": {"folded": 2}})
    with _stored(list_asked=[_entry(1, what="todo.changed"), *batch]):
        said = (await reader.listed(USER, ASKED, ZONE)).splitlines()
    assert len(said) == lines
    assert said[0].startswith("e1 ")
    assert said[1].startswith("e2 ")
    if lines == 2:
        assert said[1].endswith("(4 of these together, this is one)")


async def test_a_list_keeps_the_newest_first_even_when_a_batch_is_folded_among_them() -> None:
    batch = [_entry(n, cause="ask:1") for n in (2, 4, 5, 6)]
    others = [_entry(n, cause=f"c{n}") for n in (1, 3, 7)]
    with _stored(list_asked=sorted([*batch, *others], key=lambda entry: entry.id)):
        said = (await reader.listed(USER, ASKED, ZONE)).splitlines()
    assert [text.split()[0] for text in said] == ["e1", "e2", "e3", "e7"]


@pytest.mark.parametrize(
    ("found", "tail"),
    [(12, None), (13, "(+1 more; narrow it with what, on, result or a later since)")],
)
async def test_a_long_list_says_how_much_it_left_out(found: int, tail: str | None) -> None:
    with _stored(list_asked=[_entry(n) for n in range(1, found + 1)]):
        said = (await reader.listed(USER, ASKED, ZONE)).splitlines()
    assert len(said) == (12 if tail is None else 13)
    assert tail is None or said[-1] == tail


async def test_a_list_that_hit_the_read_limit_says_it_is_not_all() -> None:
    with _stored(list_asked=[_entry(n, on_id="w") for n in range(1, 301)]):
        said = await reader.listed(USER, ASKED, ZONE)
    assert said.splitlines()[1] == "(only the newest 300 were read; count=true counts them all)"


async def test_nothing_found_says_since_when_it_looked() -> None:
    nothing_there = "Nothing on record since Dec 27 15:30 for that."
    with _stored(list_asked=[]):
        assert await reader.listed(USER, ASKED, ZONE) == nothing_there
        assert await reader.counted(USER, ASKED, ZONE) == nothing_there


def _count(number: int, **changes: object) -> TimelineCount:
    return TimelineCount.model_validate(
        {
            "what": "workflow.ran",
            "on_name": None,
            "result": Result.DONE,
            "why": None,
            "count": number,
            "last_at": NOW - MINUTE,
            "last_id": number,
            **changes,
        }
    )


async def test_counts_say_what_how_it_ended_and_which_was_last() -> None:
    counts = [_count(9, on_name="Report", result=Result.FAILED, why=Why.TIMED_OUT), _count(2)]
    with _stored(count_asked=counts):
        assert await reader.counted(USER, ASKED, ZONE) == (
            '9 x workflow.ran "Report" failed timed_out (last e9 15:29)\n'
            "2 x workflow.ran done (last e2 15:29)"
        )


@pytest.mark.parametrize(("kinds", "tail"), [(24, None), (26, "(+2 rarer kinds)")])
async def test_counts_stop_at_two_dozen_kinds(kinds: int, tail: str | None) -> None:
    with _stored(count_asked=[_count(n) for n in range(1, kinds + 1)]):
        said = (await reader.counted(USER, ASKED, ZONE)).splitlines()
    assert len(said) == (24 if tail is None else 25)
    assert tail is None or said[-1] == tail


@contextmanager
def _linked(
    opened: TimelineEntry, *causes: TimelineEntry, caused: list[TimelineEntry] | None = None
) -> Generator[AsyncMock]:
    known = {entry.key: entry for entry in (opened, *causes)}
    listed = AsyncMock(return_value=caused or [])
    with patch.multiple(
        reader.timeline_entries_repository,
        get_entry=AsyncMock(return_value=opened),
        get_by_key=AsyncMock(side_effect=lambda _user, key: known.get(key)),
        list_caused=listed,
    ):
        yield listed


async def test_an_entry_opens_with_what_led_to_it_and_what_it_led_to() -> None:
    opened = _entry(1, cause="k2", details={"about": {"app": "ü"}})
    children = [_entry(3, on_id="c"), _entry(4, on_id="c"), _entry(5)]
    with _linked(opened, _entry(2, cause="k6"), _entry(6, cause="gone"), caused=children) as listed:
        said = await reader.chain(USER, 1, ZONE)
    listed.assert_awaited_once_with(USER, "k1", limit=300)
    assert said.splitlines() == [
        'because of e6 15:24 workflow.ran "Report" done by schedule',
        'because of e2 15:28 workflow.ran "Report" done by schedule',
        '> e1 15:29 workflow.ran "Report" done by schedule',
        '  details: {"app": "ü"}',
        "  id: w1",
        'led to e3 15:27 workflow.ran "Report" done by schedule (2 times, this is the last)',
        'led to e5 15:25 workflow.ran "Report" done by schedule',
    ]


async def test_what_it_led_to_together_is_one_line_too() -> None:
    with _linked(_entry(1), caused=[_entry(n, cause="k1") for n in range(2, 6)]):
        said = await reader.chain(USER, 1, ZONE)
    assert said.endswith("(4 of these together, this is one)")


async def test_a_chain_that_bites_its_own_tail_ends_and_so_does_an_endless_one() -> None:
    loop = [_entry(1, cause="k2"), _entry(2, cause="k3"), _entry(3, cause="k2")]
    with _linked(*loop):
        assert (await reader.chain(USER, 1, ZONE)).count("because of") == 2
    long = [_entry(n, cause=f"k{n + 1}") for n in range(1, 20)]
    with _linked(*long):
        assert (await reader.chain(USER, 1, ZONE)).count("because of") == 12


@pytest.mark.parametrize(
    ("result", "tail"),
    [(Result.DONE, "led to nothing on record"), (Result.OPEN, "  id: w1")],
)
async def test_only_what_has_ended_can_have_led_to_nothing(result: Result, tail: str) -> None:
    with _linked(_entry(1, result=result)):
        assert (await reader.chain(USER, 1, ZONE)).splitlines()[-1] == tail


@pytest.mark.parametrize(("children", "tail"), [(15, None), (17, "led to 2 more")])
async def test_a_long_aftermath_is_cut_and_counted(children: int, tail: str | None) -> None:
    caused = [_entry(n, what=f"thing{n}.made") for n in range(2, children + 2)]
    with _linked(_entry(1), caused=caused):
        said = (await reader.chain(USER, 1, ZONE)).splitlines()
    assert sum(text.startswith("led to e") for text in said) == 15
    assert said[-1] == tail if tail else said[-1].startswith("led to e")


async def test_an_entry_that_is_not_theirs_does_not_exist() -> None:
    with _stored(get_entry=None):
        assert await reader.chain(USER, 9, ZONE) == "There is no e9 on this user's timeline."


def _gap(last: timedelta, usual: timedelta, name: str | None = "Digest") -> UsualGap:
    return UsualGap(
        what="workflow.ran", on_id="w1", on_name=name, times=6, last_at=NOW - last, usual_gap=usual
    )


async def test_the_overview_says_how_things_stand_in_the_order_they_matter() -> None:
    day = timedelta(days=1)
    asked = _entry(2, what="approval.asked", result=Result.OPEN, why=Why.AWAITING_ANSWER)
    stuck = _entry(20, what="work.ran", result=Result.OPEN)
    fresh = _entry(15, what="work.ran", result=Result.OPEN)
    failure = _entry(1, result=Result.FAILED, why=Why.TIMED_OUT, on_id="w")
    counts = [
        _count(3, what="message.answered"),
        _count(5, what="reminder.sent"),
        _count(1, what="message.answered", result=Result.NOTHING),
        _count(8, what="event.received", result=Result.NOTHING),
        _count(9, what="reminder.sent", result=Result.FAILED),
        _count(7, what="todo.changed"),
    ]
    with _stored(
        list_problems=[failure, failure.model_copy(update={"id": 5})],
        list_open=[asked, stuck, fresh],
        usual_gaps=[_gap(day * 4, day), _gap(day * 3, day), _gap(day * 4, day, name=None)],
        count_asked=counts,
    ) as reads:
        said = await reader.overview(USER, SINCE, ZONE)
    assert said.splitlines() == [
        "Since Dec 27 15:30, times are Asia/Kolkata.",
        "WENT WRONG (2):",
        'e1 15:29 workflow.ran "Report" FAILED timed_out by schedule (2 times, this is the last)',
        "WAITING ON THE USER:",
        'e2 15:28 approval.asked "Report" OPEN awaiting_answer by schedule (open for 2m)',
        "STARTED AND NOT FINISHED:",
        'e20 15:10 work.ran "Report" OPEN by schedule (open for 20m)',
        "GONE QUIET (used to happen regularly):",
        'workflow.ran "Digest" worked 6 times, about every 1d; last Dec 24 15:30',
        'workflow.ran "w1" worked 6 times, about every 1d; last Dec 24 15:30',
        "WORKED: reminder.sent 5, message.answered 4",
    ]
    reads["list_problems"].assert_awaited_once_with(USER, SINCE, limit=300)
    reads["list_open"].assert_awaited_once_with(USER, limit=300)
    reads["usual_gaps"].assert_awaited_once_with(USER, NOW - timedelta(days=90))
    reads["count_asked"].assert_awaited_once_with(USER, TimelineFilter(since=SINCE))


async def test_a_quiet_day_says_so() -> None:
    with _stored():
        assert await reader.overview(USER, SINCE, ZONE) == (
            "Since Dec 27 15:30, times are Asia/Kolkata.\nWENT WRONG: nothing on record."
        )


async def test_something_frequent_is_not_quiet_within_the_hour() -> None:
    often = MINUTE * 5
    with _stored(usual_gaps=[_gap(timedelta(hours=1), often)]):
        assert "GONE QUIET" not in await reader.overview(USER, SINCE, ZONE)
    with _stored(usual_gaps=[_gap(timedelta(hours=1, seconds=1), often)]):
        assert "GONE QUIET" in await reader.overview(USER, SINCE, ZONE)


@pytest.mark.parametrize(("problems", "tail"), [(12, False), (14, True)])
async def test_a_bad_day_lists_a_dozen_and_counts_the_rest(problems: int, tail: bool) -> None:
    bad = [_entry(n, result=Result.FAILED) for n in range(1, problems + 1)]
    with _stored(list_problems=bad):
        said = (await reader.overview(USER, SINCE, ZONE)).splitlines()
    assert said[1] == f"WENT WRONG ({problems}):"
    assert len(said) == 15 if tail else len(said) == 14
    assert ('(+2 more: result="problems")' in said) is tail


async def test_problems_from_one_cause_are_one_line_in_the_overview() -> None:
    bad = [_entry(n, result=Result.REFUSED, cause="ask:1") for n in range(1, 5)]
    with _stored(list_problems=bad):
        said = await reader.overview(USER, SINCE, ZONE)
    assert said.endswith("(4 of these together, this is one)")


async def test_what_gaia_must_know_is_the_five_newest_in_the_users_own_time() -> None:
    bad = [_entry(n, result=Result.FAILED, why=Why.TIMED_OUT) for n in range(1, 8)]
    slip = _entry(9, result=Result.FAILED, why=Why.BAD_INPUT)
    on_screen = _entry(10, what=Kind.REQUEST_MADE, result=Result.REFUSED, why=Why.NO_PLAN)
    zone = AsyncMock(return_value=ZONE)
    with (
        _stored(list_problems=[slip, on_screen, *bad]) as reads,
        patch.object(reader, "resolve_user_timezone", zone),
    ):
        said = await reader.trouble(USER)
    zone.assert_awaited_once_with(USER)
    reads["list_problems"].assert_awaited_once_with(USER, NOW - timedelta(days=2), limit=300)
    assert said == [reader.line(entry, ZONE, NOW) for entry in bad[:5]]


async def test_trouble_from_one_cause_is_one_line_and_none_costs_no_more_reads() -> None:
    together = [_entry(n, result=Result.DIED, cause="deploy") for n in range(1, 5)]
    zone = AsyncMock(return_value=ZONE)
    with patch.object(reader, "resolve_user_timezone", zone):
        with _stored(list_problems=together):
            [said] = await reader.trouble(USER)
        assert said.endswith("(4 of these together, this is one)")
        zone.reset_mock()
        with _stored():
            assert await reader.trouble(USER) == []
    zone.assert_not_awaited()


def test_a_kind_nobody_records_is_answered_with_all_there_are() -> None:
    assert reader.unknown_kinds([]) is None
    assert reader.unknown_kinds(["workflow.ran", "todo.changed", "app_account.*"]) is None
    # A family is named whole: "todo.*", not the start of its name.
    assert reader.unknown_kinds(["tod.*"]) is not None
    said = reader.unknown_kinds(["workflow.runs", "nonsense.*", "todo.ran"])
    assert said is not None
    first, *kinds = said.splitlines()
    assert first == "No kind is called workflow.runs, nonsense.*. They are:"
    assert "todo.changed" in kinds
    assert "todo.changed: " not in said
    assert "workflow.ran: a workflow's run" in kinds
