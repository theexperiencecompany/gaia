"""What GAIA reads from a timeline on real Postgres: short, honest, in order, and only ever this user's."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TypedDict, Unpack

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.agents.tools.timeline_tool import timeline
from app.constants.timeline import Kind, Who, Why
from app.db.repositories.timeline_entries import timeline_entries_repository
from app.models.timeline_models import Attempt, Outcome, done, failed, nothing, refused
from app.services.timeline.reader import UnreadableTimeError, since_when, trouble
from app.services.timeline.sweep import fold_unmatched_events
from app.utils.timezone import Timezone

USER = "6812f0b3c9a14e2b7d5a9e01"
OTHER = "6812f0b3c9a14e2b7d5a9e02"
KOLKATA = Timezone.parse_strict("Asia/Kolkata")


@pytest.fixture(autouse=True)
async def _people(pg_engine: AsyncEngine, make_user: MakeUser) -> None:
    await make_user(USER)
    await make_user(OTHER)
    async with pg_engine.begin() as connection:
        await connection.execute(text("DELETE FROM timeline_entries"))


async def _ask(*, reader: str = USER, **arguments: object) -> str:
    return str(await timeline.ainvoke(arguments, {"configurable": {"user_id": reader}}))


class _About(TypedDict, total=False):
    on_name: str
    on_id: str
    cause: str
    why: Why


async def _tell(
    kind: Kind,
    outcome: Outcome | None,
    *,
    key: str,
    user_id: str = USER,
    **about: Unpack[_About],
) -> int:
    attempt = Attempt(kind, key, Who.GAIA, **about)
    written = (
        await timeline_entries_repository.start(user_id, attempt)
        if outcome is None
        else await timeline_entries_repository.tell(user_id, attempt, outcome)
    )
    assert written is not None
    return written.id


async def _age(engine: AsyncEngine, entry_id: int, by: timedelta) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text("UPDATE timeline_entries SET at = at - CAST(:by AS interval) WHERE id = :id"),
            {"by": by, "id": entry_id},
        )


async def test_the_overview_puts_what_went_wrong_first_and_what_worked_last(
    pg_engine: AsyncEngine,
) -> None:
    await _tell(
        Kind.WORKFLOW_RAN,
        refused(Why.NOT_CONNECTED),
        key="r1",
        on_name="Morning report",
        on_id="w1",
    )
    await _tell(Kind.APPROVAL_ASKED, None, key="a1", on_name="Send to Bob", why=Why.AWAITING_ANSWER)
    stuck = await _tell(Kind.WORK_RAN, None, key="k1")
    await _age(pg_engine, stuck, timedelta(hours=2))
    for number in range(3):
        await _tell(Kind.MESSAGE_ANSWERED, done(), key=f"m{number}", on_id="c1")

    said = (await _ask()).splitlines()

    order = [
        said.index(next(row for row in said if row.startswith(head)))
        for head in ("WENT WRONG (1)", "WAITING ON THE USER", "STARTED AND NOT FINISHED", "WORKED")
    ]
    assert order == sorted(order)
    assert 'workflow.ran "Morning report" REFUSED not_connected' in said[order[0] + 1]
    assert 'approval.asked "Send to Bob" OPEN' in said[order[1] + 1]
    assert "open for 2h" in said[order[2] + 1]
    assert said[order[3]] == "WORKED: message.answered 3"


async def test_a_failure_that_has_worked_since_is_no_longer_trouble() -> None:
    await _tell(Kind.WORKFLOW_RAN, failed(Why.MODEL_FAILED), key="r1", on_id="w1", on_name="Report")
    assert len(await trouble(USER)) == 1
    await _tell(Kind.WORKFLOW_RAN, done(), key="r2", on_id="w1", on_name="Report")
    assert await trouble(USER) == []


async def test_the_agents_own_bad_argument_is_not_put_in_front_of_it() -> None:
    await _tell(Kind.TOOL_CALLED, refused(Why.BAD_INPUT), key="t1", on_id="T")
    assert await trouble(USER) == []


async def test_the_same_failure_many_times_is_one_line() -> None:
    for number in range(40):
        await _tell(
            Kind.MESSAGE_SENT,
            failed(Why.SERVICE_REJECTED, "country restricted", code="130497"),
            key=f"s{number}",
            on_id="c1",
            on_name="whatsapp",
        )
    (line,) = await trouble(USER)
    assert "130497: country restricted; 40 times, this is the last" in line
    assert (await _ask(what=["message.*"])).count("\n") == 0


async def test_one_entry_shows_what_led_to_it_and_what_it_led_to() -> None:
    asked = await _tell(Kind.MESSAGE_ANSWERED, done(), key="log:m1", on_name="whatsapp")
    ran = await _tell(
        Kind.WORK_RAN, failed(Why.MODEL_FAILED, "Gmail said no"), key="log:w", cause="log:m1"
    )
    call = await _tell(
        Kind.TOOL_CALLED, failed(Why.SIGN_IN_EXPIRED, "401"), key="t", cause="log:w", on_id="GMAIL"
    )

    said = (await _ask(entry=ran)).splitlines()

    assert said[0].startswith(f"because of e{asked} ")
    assert said[1].startswith(f"> e{ran} ")
    assert "Gmail said no" in said[1]
    assert said[-1].startswith(f"led to e{call} ")


async def test_a_chain_that_loops_ends() -> None:
    first = await _tell(Kind.WORK_RAN, done(), key="a", cause="b")
    await _tell(Kind.WORK_RAN, done(), key="b", cause="a")
    assert "because of" in await _ask(entry=first)


async def test_another_users_entry_is_not_there_whatever_is_asked() -> None:
    theirs = await _tell(
        Kind.WORKFLOW_RAN,
        failed(Why.UNKNOWN, "their secret"),
        key="r",
        user_id=OTHER,
        on_name="Theirs",
    )
    asks: tuple[dict[str, object], ...] = (
        {},
        {"entry": theirs},
        {"on": "Theirs"},
        {"count": True},
        {"result": "problems"},
    )
    for arguments in asks:
        said = str(await timeline.ainvoke(arguments, {"configurable": {"user_id": USER}}))
        assert "their secret" not in said
        assert "Theirs" not in said
    assert "their secret" in await _ask(reader=OTHER, entry=theirs)


async def test_filters_narrow_and_say_so_when_nothing_is_left() -> None:
    await _tell(Kind.REMINDER_SENT, done(), key="r1", on_name="Pay rent", on_id="r")
    await _tell(Kind.EVENT_RECEIVED, nothing(Why.NO_MATCH), key="e1", on_name="new_email")

    assert "Pay rent" in await _ask(on="rent")
    assert "new_email" not in await _ask(on="rent")
    assert "new_email" in await _ask(why="no_match")
    assert (await _ask(what=["push.*"])).startswith("Nothing on record since ")
    assert (await _ask(count=True, what=["event.*"])).startswith(
        '1 x event.received "new_email" nothing no_match'
    )


async def test_a_change_reads_as_before_and_after(pg_engine: AsyncEngine) -> None:
    async with pg_engine.begin() as connection:
        await connection.execute(
            text("UPDATE users SET timezone = 'Asia/Kolkata' WHERE id = :id"), {"id": USER}
        )
        await connection.execute(
            text("UPDATE users SET timezone = 'Europe/Paris' WHERE id = :id"), {"id": USER}
        )
    said = await _ask(what=["account.*"])
    assert "timezone Asia/Kolkata -> Europe/Paris" in said


async def test_a_page_that_said_no_on_the_screen_is_not_brought_up_again_but_a_crash_is() -> None:
    page = "POST /api/v1/image/generate"
    await _tell(Kind.REQUEST_MADE, refused(Why.NO_PLAN), key="p1", on_id=page, on_name="Draw")
    assert await trouble(USER) == []
    await _tell(Kind.REQUEST_MADE, failed(Why.OUR_ERROR), key="p2", on_id=page, on_name="Draw")
    [crash] = await trouble(USER)
    assert "our_error" in crash


@pytest.mark.parametrize("ended", ["deleted", "a chat nobody writes in"])
async def test_what_ended_or_was_never_regular_has_not_gone_quiet(
    pg_engine: AsyncEngine, ended: str
) -> None:
    kind = Kind.WORKFLOW_RAN if ended == "deleted" else Kind.MESSAGE_ANSWERED
    for days in range(10, 4, -1):
        entry = await _tell(kind, done(), key=f"d{days}", on_id="w1", on_name="Daily digest")
        await _age(pg_engine, entry, timedelta(days=days))
    if ended == "deleted":
        async with pg_engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO timeline_entries (user_id, what, who, on_id, result, key, ended_at)"
                    " VALUES (:user, 'workflow.deleted', 'user', 'w1', 'done', 'x', now())"
                ),
                {"user": USER},
            )
    assert "GONE QUIET" not in await _ask()


async def test_a_problem_says_which_app_it_was_about_without_being_opened() -> None:
    await _tell(Kind.WORKFLOW_RAN, refused(Why.SIGN_IN_EXPIRED, app="gmail"), key="r1", on_id="w1")
    [said] = await trouble(USER)
    assert '{"app": "gmail"}' in said


async def test_events_a_workflows_own_rule_skipped_are_found_under_its_name_and_never_as_worked(
    pg_engine: AsyncEngine,
) -> None:
    workflow = "66f0000000000000000000aa"
    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO workflows (id, user_id, title, trigger_type, delivery)"
                " VALUES (:id, :user, 'Invoice alerts', 'integration', 'now')"
            ),
            {"id": workflow, "user": USER},
        )
        for number in range(3):
            await connection.execute(
                text(
                    "INSERT INTO workflow_gate_skips (workflow_id, event, at, certainty)"
                    " VALUES (:id, 'Ana · lunch?', now() - make_interval(hours => :n), 0.97)"
                ),
                {"id": workflow, "n": number},
            )
    said = await _ask(on="invoice", what=["workflow.skipped"])
    assert 'workflow.skipped "Invoice alerts" NOTHING filtered_out' in said
    assert "3 times" in said
    assert "lunch" not in said
    assert "WORKED" not in await _ask()

    async with pg_engine.begin() as connection:
        await connection.execute(text("UPDATE timeline_entries SET at = at - interval '3 days'"))
    assert await fold_unmatched_events() == 3
    counts = await _ask(on=workflow, what=["workflow.skipped"], since="1w", count=True)
    assert counts.startswith('3 x workflow.skipped "Invoice alerts"')


async def test_something_that_stopped_happening_is_noticed(pg_engine: AsyncEngine) -> None:
    for days in range(10, 4, -1):
        entry = await _tell(
            Kind.WORKFLOW_RAN, done(), key=f"d{days}", on_id="w1", on_name="Daily digest"
        )
        await _age(pg_engine, entry, timedelta(days=days))
    said = await _ask()
    assert "GONE QUIET" in said
    assert 'workflow.ran "Daily digest" worked 6 times, about every 1d' in said


async def test_a_secret_in_stored_words_is_hidden_when_read() -> None:
    entry = await _tell(
        Kind.EMAIL_SENT, failed(Why.UNKNOWN, "POST failed: api_key=re_live_123456"), key="e1"
    )
    said = await _ask(entry=entry)
    assert "re_live" not in said
    assert "[hidden]" in said


NOW = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("asked", "moment"),
    [
        (None, NOW - timedelta(days=1)),
        ("2h", NOW - timedelta(hours=2)),
        ("1w", NOW - timedelta(weeks=1)),
        ("9999d", NOW - timedelta(days=90)),
        ("2026-12-27", datetime(2026, 12, 26, 18, 30, tzinfo=UTC)),
        ("2026-12-27T09:00", datetime(2026, 12, 27, 3, 30, tzinfo=UTC)),
        ("2026-12-27T09:00+00:00", datetime(2026, 12, 27, 9, 0, tzinfo=UTC)),
    ],
)
def test_since_is_read_in_the_users_own_time(asked: str | None, moment: datetime) -> None:
    assert since_when(asked, KOLKATA, NOW) == moment


async def test_a_time_nobody_can_read_is_said_to_be_one() -> None:
    with pytest.raises(UnreadableTimeError):
        since_when("a while ago", KOLKATA, NOW)
    assert "neither how long ago" in await _ask(since="a while ago")


async def test_many_things_answered_by_one_press_are_one_line_and_each_is_still_there() -> None:
    ids = [
        await _tell(
            Kind.APPROVAL_ASKED,
            done(),
            key=f"a{n}",
            on_id=f"ap{n}",
            on_name=f"Send {n}",
            cause="log:r",
        )
        for n in range(240)
    ]
    said = await _ask(what=["approval.*"])
    assert said.count("\n") == 0
    assert "240 of these together" in said
    assert "Send 7" in await _ask(entry=ids[7])
