"""The unit of work on real Postgres: one transaction, joined by nesting, effects only after commit, re-run whole when it loses a conflict."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import contextlib
from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from sqlalchemy import Executable, TextClause, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.db import DEADLOCK_DETECTED, SERIALIZATION_FAILURE
from app.constants.payments import CLAIMED_STATUS
import app.db.postgresql as postgresql_module
from app.db.repositories.errors import AlreadyExistsError
from app.db.repositories.processed_webhooks import ProcessedWebhooksRepository
from app.db.tables.identity import UserRow
from app.db.timeline_context import timeline_setting
from app.db.unit_of_work import (
    AfterCommitError,
    UnitFailedError,
    UnitOfWork,
    current_unit,
    unit_of_work,
)
from app.models.payment_models import ProcessedWebhookDocument, ProcessedWebhookUpdate
from shared.py.wide_events import log, log_context

pytestmark = pytest.mark.usefixtures("pg_engine")

webhooks = ProcessedWebhooksRepository()


def _webhook(webhook_id: str) -> ProcessedWebhookDocument:
    return ProcessedWebhookDocument(
        webhook_id=webhook_id,
        event_type="subscription.active",
        status=CLAIMED_STATUS,
        processed_at=datetime.now(UTC),
    )


async def _committed_ids(engine: AsyncEngine) -> set[str]:
    """Read webhook ids on a connection of its own: what another request would see."""
    async with engine.connect() as connection:
        rows = await connection.execute(text("SELECT webhook_id FROM processed_webhooks"))
        return {str(row[0]) for row in rows}


#: One advisory lock two transactions fight over, so a statement stays in flight until it is let go.
_HOLD_LOCK = text("SELECT pg_advisory_xact_lock(4207)")
_WAIT_THEN_FAIL = text("SELECT 1 / (length(pg_advisory_xact_lock(4207)::text))")


async def _until_a_statement_waits(engine: AsyncEngine) -> None:
    """Return once Postgres itself reports a statement waiting on the advisory lock."""
    waiting = text(
        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"
        " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
    )
    async with asyncio.timeout(10), engine.connect() as connection:
        while not (await connection.execute(waiting)).scalar_one():
            pass


class TestTransaction:
    async def test_writes_in_a_unit_commit_together_and_are_invisible_until_then(
        self, pg_engine: AsyncEngine
    ) -> None:
        @unit_of_work
        async def both() -> None:
            await webhooks.create(_webhook("a"))
            await webhooks.create(_webhook("b"))
            assert await _committed_ids(pg_engine) == set()
            assert await webhooks.get("a") is not None  # the unit reads its own write

        await both()

        assert await _committed_ids(pg_engine) == {"a", "b"}

    async def test_a_raise_rolls_back_every_write_in_the_unit(self, pg_engine: AsyncEngine) -> None:
        @unit_of_work
        async def crashes() -> None:
            await webhooks.create(_webhook("a"))
            raise RuntimeError("crash between the claim and the write")

        with pytest.raises(RuntimeError):
            await crashes()

        assert await _committed_ids(pg_engine) == set()

    async def test_a_cancellation_rolls_back_too(self, pg_engine: AsyncEngine) -> None:
        @unit_of_work
        async def cancelled() -> None:
            await webhooks.create(_webhook("a"))
            raise asyncio.CancelledError

        with pytest.raises(asyncio.CancelledError):
            await cancelled()

        assert await _committed_ids(pg_engine) == set()

    async def test_discard_rolls_back_without_raising(self, pg_engine: AsyncEngine) -> None:
        ran: list[str] = []

        async def effect() -> None:
            ran.append("effect")

        @unit_of_work
        async def discarded() -> None:
            await webhooks.create(_webhook("a"))
            current_unit().after_commit(effect)
            current_unit().discard()

        await discarded()

        assert await _committed_ids(pg_engine) == set()
        assert ran == []

    async def test_a_nested_unit_joins_the_outer_one(self, pg_engine: AsyncEngine) -> None:
        joined: list[bool] = []

        @unit_of_work
        async def inner(outer: UnitOfWork) -> None:
            joined.append(current_unit() is outer)
            await webhooks.create(_webhook("inner"))

        @unit_of_work
        async def outer_fails() -> None:
            await inner(outer=current_unit())
            raise RuntimeError("the outer unit fails after the inner one finished")

        with pytest.raises(RuntimeError):
            await outer_fails()

        assert joined == [True]

        assert await _committed_ids(pg_engine) == set()

    async def test_current_unit_is_refused_outside_a_unit_and_after_its_unit_closed(self) -> None:
        refused = "^current_unit\\(\\) called outside a @unit_of_work function$"
        with pytest.raises(RuntimeError, match=refused):
            current_unit()

        release = asyncio.Event()

        async def after_its_unit() -> None:
            await release.wait()
            current_unit()

        @unit_of_work
        async def spawns() -> asyncio.Task[None]:
            return asyncio.create_task(after_its_unit())

        task = await spawns()
        release.set()
        with pytest.raises(RuntimeError, match=refused):
            await task

    async def test_a_call_outside_any_unit_commits_on_its_own(self, pg_engine: AsyncEngine) -> None:
        await webhooks.create(_webhook("alone"))

        assert await _committed_ids(pg_engine) == {"alone"}

    async def test_concurrent_calls_in_one_unit_share_its_connection_in_turn(
        self, pg_engine: AsyncEngine
    ) -> None:
        @unit_of_work
        async def five() -> None:
            await asyncio.gather(*(webhooks.create(_webhook(f"w{n}")) for n in range(5)))

        await five()

        assert await _committed_ids(pg_engine) == {f"w{n}" for n in range(5)}


class TestFailedStatement:
    """Postgres answers a COMMIT after a failed statement with a silent rollback."""

    async def test_a_unit_that_caught_a_failed_statement_raises_and_runs_no_effect(
        self, pg_engine: AsyncEngine
    ) -> None:
        await webhooks.create(_webhook("taken"))
        ran: list[str] = []

        async def effect() -> None:
            ran.append("effect")

        @unit_of_work
        async def carries_on() -> str:
            await webhooks.create(_webhook("lost"))
            current_unit().after_commit(effect)
            with contextlib.suppress(AlreadyExistsError):
                await webhooks.create(_webhook("taken"))
            return "saved"

        with pytest.raises(Exception, match="nothing it wrote was saved") as caught:
            await carries_on()

        assert isinstance(caught.value, UnitFailedError)
        assert str(caught.value) == (
            "a statement in this unit of work failed, so nothing it wrote was saved"
        )
        assert isinstance(caught.value.__cause__, DBAPIError)
        assert ran == []
        assert await _committed_ids(pg_engine) == {"taken"}

    async def test_a_caught_conflict_is_still_re_run(self, pg_engine: AsyncEngine) -> None:
        attempts: list[int] = []

        @unit_of_work
        async def swallows_a_conflict() -> None:
            attempts.append(1)
            await webhooks.create(_webhook("a"))
            if len(attempts) == 1:
                with contextlib.suppress(DBAPIError):
                    await current_unit().execute(_lose(DEADLOCK_DETECTED))

        await swallows_a_conflict()

        assert len(attempts) == 2
        assert await _committed_ids(pg_engine) == {"a"}

    async def test_a_statement_cancelled_by_a_caught_timeout_fails_the_unit(
        self, pg_engine: AsyncEngine
    ) -> None:
        @unit_of_work
        async def gives_up_on_a_slow_read() -> None:
            await webhooks.create(_webhook("a"))
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(0.05):
                    await current_unit().execute(text("SELECT pg_sleep(5)"))

        with pytest.raises(UnitFailedError):
            await gives_up_on_a_slow_read()

        assert await _committed_ids(pg_engine) == set()

    async def test_a_discarded_unit_with_a_failed_statement_still_ends_quietly(
        self, pg_engine: AsyncEngine
    ) -> None:
        @unit_of_work
        async def discards() -> str:
            with contextlib.suppress(DBAPIError):
                await current_unit().execute(_lose("22012"))
            current_unit().discard()
            return "nothing to save"

        assert await discards() == "nothing to save"


class TestParallelStepsOfARolledBackUnit:
    async def test_a_step_still_running_saves_nothing_after_the_rollback(
        self, pg_engine: AsyncEngine
    ) -> None:
        rolled_back = asyncio.Event()
        first_write = asyncio.Event()
        steps: list[asyncio.Task[None]] = []

        async def keeps_going() -> None:
            await webhooks.create(_webhook("before"))
            first_write.set()
            await rolled_back.wait()
            await webhooks.create(_webhook("after"))

        async def fails() -> None:
            await first_write.wait()
            raise ConnectionError("one step failed")

        @unit_of_work
        async def fans_out() -> None:
            steps.append(asyncio.create_task(keeps_going()))
            await asyncio.gather(steps[0], fails())

        with pytest.raises(ConnectionError):
            await fans_out()
        rolled_back.set()
        [outcome] = await asyncio.gather(*steps, return_exceptions=True)

        assert await _committed_ids(pg_engine) == set()
        assert isinstance(outcome, UnitFailedError)
        assert str(outcome) == "the unit of work this step belongs to was rolled back"

    async def test_the_step_that_failed_is_what_the_caller_sees_while_a_statement_is_in_flight(
        self, pg_engine: AsyncEngine
    ) -> None:
        async with pg_engine.connect() as holder:
            await holder.execute(_HOLD_LOCK)

            async def waits() -> None:
                await current_unit().execute(_HOLD_LOCK)

            async def fails() -> None:
                await _until_a_statement_waits(pg_engine)
                releases.append(asyncio.create_task(holder.rollback()))
                raise ConnectionError("one step failed")

            releases: list[asyncio.Task[None]] = []

            @unit_of_work
            async def fans_out() -> None:
                await webhooks.create(_webhook("a"))
                await asyncio.gather(waits(), fails())

            with pytest.raises(ConnectionError):
                await fans_out()
            await asyncio.gather(*releases)

        assert await _committed_ids(pg_engine) == set()

    async def test_a_step_saves_nothing_after_a_caught_failure_undid_its_unit(
        self, pg_engine: AsyncEngine
    ) -> None:
        first_write, undone = asyncio.Event(), asyncio.Event()
        steps: list[asyncio.Task[None]] = []

        async def keeps_going() -> None:
            await webhooks.create(_webhook("before"))
            first_write.set()
            await undone.wait()
            await webhooks.create(_webhook("after"))

        @unit_of_work
        async def catches() -> None:
            steps.append(asyncio.create_task(keeps_going()))
            await first_write.wait()
            with contextlib.suppress(DBAPIError):
                await current_unit().execute(_lose("22012"))

        with pytest.raises(UnitFailedError):
            await catches()
        undone.set()
        [outcome] = await asyncio.gather(*steps, return_exceptions=True)

        assert isinstance(outcome, UnitFailedError)
        assert await _committed_ids(pg_engine) == set()

    async def test_a_statement_that_fails_as_the_body_returns_is_not_reported_as_saved(
        self, pg_engine: AsyncEngine
    ) -> None:
        steps: list[asyncio.Task[object]] = []
        async with pg_engine.connect() as holder:
            await holder.execute(_HOLD_LOCK)

            @unit_of_work
            async def returns_early() -> None:
                await webhooks.create(_webhook("a"))
                steps.append(asyncio.create_task(current_unit().execute(_WAIT_THEN_FAIL)))
                await _until_a_statement_waits(pg_engine)
                steps.append(asyncio.create_task(holder.rollback()))

            with pytest.raises(UnitFailedError):
                await returns_early()
            await asyncio.gather(*steps, return_exceptions=True)

        assert await _committed_ids(pg_engine) == set()

    async def test_a_step_still_connecting_when_the_body_returns_is_saved_with_the_unit(
        self, pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        connecting, connected = asyncio.Event(), asyncio.Event()
        steps: list[asyncio.Task[object]] = []

        async def slow_engine() -> AsyncEngine:
            connecting.set()
            await connected.wait()
            return pg_engine

        monkeypatch.setattr(postgresql_module, "get_postgresql_engine", slow_engine)
        idle = pg_engine.pool.status()

        @unit_of_work
        async def returns_early() -> None:
            steps.append(asyncio.create_task(webhooks.create(_webhook("a"))))
            await connecting.wait()
            asyncio.get_running_loop().call_soon(connected.set)

        await returns_early()
        await asyncio.gather(*steps)

        assert await _committed_ids(pg_engine) == {"a"}
        assert pg_engine.pool.status() == idle

    async def test_a_held_unit_refuses_a_statement_once_it_has_ended(self) -> None:
        held: list[UnitOfWork] = []

        @unit_of_work
        async def leaks_itself() -> None:
            held.append(current_unit())

        await leaks_itself()

        with pytest.raises(
            UnitFailedError, match="^a statement reached a unit of work that had already ended$"
        ):
            await held[0].execute(text("SELECT 1"))


class TestAfterCommit:
    async def test_an_effect_runs_after_commit_and_sees_the_committed_rows(
        self, pg_engine: AsyncEngine
    ) -> None:
        seen: list[set[str]] = []

        async def effect() -> None:
            seen.append(await _committed_ids(pg_engine))

        @unit_of_work
        async def writes() -> None:
            await webhooks.create(_webhook("a"))
            current_unit().after_commit(effect)
            assert seen == []

        await writes()

        assert seen == [{"a"}]

    async def test_an_effect_registered_by_a_nested_unit_waits_for_the_outer_commit(self) -> None:
        ran: list[str] = []

        async def effect() -> None:
            ran.append("effect")

        @unit_of_work
        async def inner() -> None:
            current_unit().after_commit(effect)

        @unit_of_work
        async def outer() -> None:
            await inner()
            assert ran == []

        await outer()

        assert ran == ["effect"]

    async def test_a_rolled_back_unit_runs_no_effect(self) -> None:
        ran: list[str] = []

        async def effect() -> None:
            ran.append("effect")

        @unit_of_work
        async def fails() -> None:
            current_unit().after_commit(effect)
            raise RuntimeError("boom")

        with pytest.raises(RuntimeError):
            await fails()

        assert ran == []

    async def test_a_failed_effect_is_raised_after_the_rest_ran_and_the_writes_stand(
        self, pg_engine: AsyncEngine
    ) -> None:
        ran: list[str] = []

        async def fails() -> None:
            raise ConnectionError("queue down")

        async def succeeds() -> None:
            ran.append("second")

        @unit_of_work
        async def commits() -> None:
            await webhooks.create(_webhook("a"))
            current_unit().after_commit(fails)
            current_unit().after_commit(succeeds)

        with pytest.raises(AfterCommitError) as caught:
            await commits()

        assert ran == ["second"]
        assert caught.value.message == "side effects failed after commit"
        assert [type(e) for e in caught.value.exceptions] == [ConnectionError]
        assert await _committed_ids(pg_engine) == {"a"}


class TestLazyConnection:
    async def test_a_unit_that_runs_no_statement_never_dials_the_database(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def no_database() -> AsyncEngine:
            raise AssertionError("a unit with no statement opened a connection")

        monkeypatch.setattr(postgresql_module, "get_postgresql_engine", no_database)
        ran: list[str] = []

        async def effect() -> None:
            ran.append("effect")

        @unit_of_work
        async def only_an_effect() -> None:
            current_unit().after_commit(effect)

        await only_an_effect()

        assert ran == ["effect"]

    async def test_a_task_that_outlives_its_unit_opens_its_own(
        self, pg_engine: AsyncEngine
    ) -> None:
        release = asyncio.Event()

        async def late_write() -> None:
            await release.wait()
            await webhooks.create(_webhook("late"))

        @unit_of_work
        async def spawns() -> asyncio.Task[None]:
            return asyncio.create_task(late_write())

        task = await spawns()
        release.set()
        await task

        assert await _committed_ids(pg_engine) == {"late"}

    async def test_a_step_of_a_saved_unit_may_write_on_its_own_afterwards(
        self, pg_engine: AsyncEngine
    ) -> None:
        first_write, saved = asyncio.Event(), asyncio.Event()

        async def keeps_going() -> None:
            await webhooks.create(_webhook("before"))
            first_write.set()
            await saved.wait()
            await webhooks.create(_webhook("after"))

        @unit_of_work
        async def spawns() -> asyncio.Task[None]:
            step = asyncio.create_task(keeps_going())
            await first_write.wait()
            return step

        step = await spawns()
        saved.set()
        await step

        assert await _committed_ids(pg_engine) == {"before", "after"}


def _append(webhook_id: str, tag: str) -> TextClause:
    """Append tag to a webhook's message, taking its row lock until the transaction ends."""
    return text(
        "UPDATE processed_webhooks SET message = coalesce(message, '') || :tag || ';'"
        " WHERE webhook_id = :webhook_id"
    ).bindparams(tag=tag, webhook_id=webhook_id)


async def _tags(engine: AsyncEngine) -> dict[str, list[str]]:
    """Return each committed webhook's appended tags, sorted."""
    async with engine.connect() as connection:
        rows = await connection.execute(text("SELECT webhook_id, message FROM processed_webhooks"))
        return {str(row[0]): sorted(str(row[1] or "").split(";")[:-1]) for row in rows}


def _lose(sqlstate: str) -> TextClause:
    """Return a statement Postgres aborts with sqlstate, as it aborts the loser of a conflict."""
    return text(
        f"DO $$ BEGIN RAISE EXCEPTION 'lost a conflict' USING ERRCODE = '{sqlstate}'; END $$"
    )


def _conflict_retries() -> list[str | None]:
    """Return the SQLSTATE of each conflict retry the open wide event recorded."""
    return [
        warning.get("sqlstate")
        for warning in log.get().get("warnings", [])
        if "lost a conflict" in str(warning.get("msg"))
    ]


class TestConflictRetry:
    async def test_a_deadlock_loser_is_re_run_whole_and_both_commit_with_one_effect_each(
        self, pg_engine: AsyncEngine
    ) -> None:
        await webhooks.create(_webhook("a"))
        await webhooks.create(_webhook("b"))
        both_hold_their_first_row = asyncio.Barrier(2)
        attempts = {"ab": 0, "ba": 0}
        effects: list[str] = []

        def crossing(name: str, first: str, second: str) -> Callable[[], Awaitable[None]]:
            @unit_of_work
            async def body() -> None:
                attempts[name] += 1

                async def effect() -> None:
                    effects.append(name)

                uow = current_unit()
                uow.after_commit(effect)
                await uow.execute(_append(first, name))
                if attempts[name] == 1:
                    await both_hold_their_first_row.wait()
                await uow.execute(_append(second, name))

            return body

        async with log_context("deadlock"):
            await asyncio.gather(crossing("ab", "a", "b")(), crossing("ba", "b", "a")())
            assert _conflict_retries() == [DEADLOCK_DETECTED]

        assert sorted(attempts.values()) == [1, 2]
        assert sorted(effects) == ["ab", "ba"]
        assert await _tags(pg_engine) == {"a": ["ab", "ba"], "b": ["ab", "ba"]}

    async def test_a_serialization_loser_behind_a_repository_call_is_re_run(
        self, pg_engine: AsyncEngine
    ) -> None:
        await webhooks.create(_webhook("a"))
        snapshot_taken = asyncio.Event()
        rival_committed = asyncio.Event()
        attempts: list[int] = []

        @unit_of_work
        async def stale_snapshot() -> None:
            attempts.append(len(attempts) + 1)
            await current_unit().execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
            await webhooks.get("a")
            if len(attempts) == 1:
                snapshot_taken.set()
                await rival_committed.wait()
            await webhooks.update("a", ProcessedWebhookUpdate(message="from the snapshot"))

        async def rival() -> None:
            await snapshot_taken.wait()
            await webhooks.update("a", ProcessedWebhookUpdate(message="from the rival"))
            rival_committed.set()

        async with log_context("serialization"):
            await asyncio.gather(stale_snapshot(), rival())
            assert _conflict_retries() == [SERIALIZATION_FAILURE]

        assert attempts == [1, 2]
        stored = await webhooks.get("a")
        assert stored is not None
        assert stored.message == "from the snapshot"

    async def test_a_body_that_loses_every_attempt_raises_its_last_conflict_after_three(
        self, pg_engine: AsyncEngine
    ) -> None:
        attempts: list[int] = []

        @unit_of_work
        async def always_loses() -> None:
            attempts.append(len(attempts) + 1)
            await webhooks.create(_webhook(f"attempt-{len(attempts)}"))
            await current_unit().execute(_lose(DEADLOCK_DETECTED))

        async with log_context("exhausted"):
            with pytest.raises(DBAPIError) as caught:
                await always_loses()
            assert _conflict_retries() == [DEADLOCK_DETECTED, DEADLOCK_DETECTED]

        assert attempts == [1, 2, 3]
        assert getattr(caught.value.orig, "sqlstate", None) == DEADLOCK_DETECTED
        assert await _committed_ids(pg_engine) == set()

    async def test_only_the_attempt_that_commits_runs_its_after_commit_effects(
        self, pg_engine: AsyncEngine
    ) -> None:
        attempts: list[int] = []
        effects: list[int] = []

        @unit_of_work
        async def loses_once() -> None:
            attempt = len(attempts) + 1
            attempts.append(attempt)

            async def effect() -> None:
                effects.append(attempt)

            current_unit().after_commit(effect)
            await webhooks.create(_webhook(f"attempt-{attempt}"))
            if attempt == 1:
                await current_unit().execute(_lose(SERIALIZATION_FAILURE))

        await loses_once()

        assert effects == [2]
        assert await _committed_ids(pg_engine) == {"attempt-2"}

    async def test_an_error_that_is_not_a_conflict_runs_once_and_propagates(
        self, pg_engine: AsyncEngine
    ) -> None:
        await webhooks.create(_webhook("taken"))
        attempts: list[int] = []
        effects: list[str] = []

        @unit_of_work
        async def duplicate() -> None:
            attempts.append(1)

            async def effect() -> None:
                effects.append("effect")

            current_unit().after_commit(effect)
            await webhooks.create(_webhook("taken"))

        async with log_context("duplicate"):
            with pytest.raises(AlreadyExistsError):
                await duplicate()
            assert _conflict_retries() == []

        assert attempts == [1]
        assert effects == []

    async def test_a_committed_body_runs_its_effect_once(self, pg_engine: AsyncEngine) -> None:
        effects: list[str] = []

        @unit_of_work
        async def writes(*, webhook_id: str) -> str:
            async def effect() -> None:
                effects.append("effect")

            current_unit().after_commit(effect)
            await webhooks.create(_webhook(webhook_id))
            return "done"

        assert await writes(webhook_id="a") == "done"

        assert effects == ["effect"]
        assert await _committed_ids(pg_engine) == {"a"}

    async def test_a_unit_called_inside_an_open_unit_joins_it_and_only_the_outermost_retries(
        self, pg_engine: AsyncEngine
    ) -> None:
        await webhooks.create(_webhook("a"))
        await webhooks.create(_webhook("b"))
        both_hold_their_first_row = asyncio.Barrier(2)
        joined: list[bool] = []
        attempts = {"ab": 0, "ba": 0}

        @unit_of_work
        async def inner(outer: UnitOfWork, name: str, first: str, second: str) -> None:
            uow = current_unit()
            joined.append(uow is outer)
            await uow.execute(_append(first, name))
            if attempts[name] == 1:
                await both_hold_their_first_row.wait()
            await uow.execute(_append(second, name))

        @unit_of_work
        async def outer_unit(name: str, first: str, second: str) -> None:
            attempts[name] += 1
            await inner(current_unit(), name, first, second)

        async with log_context("joined"):
            await asyncio.gather(outer_unit("ab", "a", "b"), outer_unit("ba", "b", "a"))
            assert _conflict_retries() == [DEADLOCK_DETECTED]

        assert joined == [True, True, True]
        assert sorted(attempts.values()) == [1, 2]
        assert await _tags(pg_engine) == {"a": ["ab", "ba"], "b": ["ab", "ba"]}


async def test_who_acts_is_said_once_a_transaction_and_only_before_a_recorded_write(
    make_user: MakeUser,
) -> None:
    user = "6812f0b3c9a14e2b7d5a9e0f"
    await make_user(user)
    said = 0

    def counted() -> Executable:
        nonlocal said
        said += 1
        return timeline_setting()

    @unit_of_work
    async def writes(*statements: Executable) -> None:
        for statement in statements:
            await current_unit().execute(statement)

    rename = update(UserRow).where(UserRow.id == user)
    with patch("app.db.unit_of_work.timeline_setting", counted):
        await writes(select(UserRow.id), rename.values(updated_at=datetime.now(UTC)))
        assert said == 0
        await writes(rename.values(timezone="Asia/Kolkata"), rename.values(timezone="Asia/Tokyo"))
        assert said == 1
        await writes(rename.values(timezone="Europe/Paris"))
        assert said == 2
