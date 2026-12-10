"""The unit of work on real Postgres: one transaction, joined by nesting, effects only after commit, re-run whole when it loses a conflict."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest
from sqlalchemy import TextClause, text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.constants.db import DEADLOCK_DETECTED, SERIALIZATION_FAILURE
from app.constants.payments import CLAIMED_STATUS
import app.db.postgresql as postgresql_module
from app.db.repositories.errors import AlreadyExistsError
from app.db.repositories.processed_webhooks import ProcessedWebhooksRepository
from app.db.unit_of_work import (
    AfterCommitError,
    TransactionBody,
    UnitOfWork,
    run_in_unit_of_work,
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


class TestTransaction:
    async def test_writes_in_a_unit_commit_together_and_are_invisible_until_then(
        self, pg_engine: AsyncEngine
    ) -> None:
        async with unit_of_work():
            await webhooks.create(_webhook("a"))
            await webhooks.create(_webhook("b"))
            assert await _committed_ids(pg_engine) == set()
            assert await webhooks.get("a") is not None  # the unit reads its own write

        assert await _committed_ids(pg_engine) == {"a", "b"}

    async def test_a_raise_rolls_back_every_write_in_the_unit(self, pg_engine: AsyncEngine) -> None:
        async def crashes() -> None:
            async with unit_of_work():
                await webhooks.create(_webhook("a"))
                raise RuntimeError("crash between the claim and the write")

        with pytest.raises(RuntimeError):
            await crashes()

        assert await _committed_ids(pg_engine) == set()

    async def test_a_cancellation_rolls_back_too(self, pg_engine: AsyncEngine) -> None:
        async def cancelled() -> None:
            async with unit_of_work():
                await webhooks.create(_webhook("a"))
                raise asyncio.CancelledError

        with pytest.raises(asyncio.CancelledError):
            await cancelled()

        assert await _committed_ids(pg_engine) == set()

    async def test_discard_rolls_back_without_raising(self, pg_engine: AsyncEngine) -> None:
        ran: list[str] = []

        async def effect() -> None:
            ran.append("effect")

        async with unit_of_work() as uow:
            await webhooks.create(_webhook("a"))
            uow.after_commit(effect)
            uow.discard()

        assert await _committed_ids(pg_engine) == set()
        assert ran == []

    async def test_a_nested_unit_joins_the_outer_one(self, pg_engine: AsyncEngine) -> None:
        joined: list[bool] = []

        async def outer_fails() -> None:
            async with unit_of_work() as outer:
                async with unit_of_work() as inner:
                    joined.append(inner is outer)
                    await webhooks.create(_webhook("inner"))
                raise RuntimeError("the outer unit fails after the inner one finished")

        with pytest.raises(RuntimeError):
            await outer_fails()

        assert joined == [True]

        assert await _committed_ids(pg_engine) == set()

    async def test_a_call_outside_any_unit_commits_on_its_own(self, pg_engine: AsyncEngine) -> None:
        await webhooks.create(_webhook("alone"))

        assert await _committed_ids(pg_engine) == {"alone"}

    async def test_concurrent_calls_in_one_unit_share_its_connection_in_turn(
        self, pg_engine: AsyncEngine
    ) -> None:
        async with unit_of_work():
            await asyncio.gather(*(webhooks.create(_webhook(f"w{n}")) for n in range(5)))

        assert await _committed_ids(pg_engine) == {f"w{n}" for n in range(5)}


class TestAfterCommit:
    async def test_an_effect_runs_after_commit_and_sees_the_committed_rows(
        self, pg_engine: AsyncEngine
    ) -> None:
        seen: list[set[str]] = []

        async def effect() -> None:
            seen.append(await _committed_ids(pg_engine))

        async with unit_of_work() as uow:
            await webhooks.create(_webhook("a"))
            uow.after_commit(effect)
            assert seen == []

        assert seen == [{"a"}]

    async def test_an_effect_registered_by_a_nested_unit_waits_for_the_outer_commit(self) -> None:
        ran: list[str] = []

        async def effect() -> None:
            ran.append("effect")

        async with unit_of_work():
            async with unit_of_work() as inner:
                inner.after_commit(effect)
            assert ran == []

        assert ran == ["effect"]

    async def test_a_rolled_back_unit_runs_no_effect(self) -> None:
        ran: list[str] = []

        async def effect() -> None:
            ran.append("effect")

        async def fails() -> None:
            async with unit_of_work() as uow:
                uow.after_commit(effect)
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

        async def commits() -> None:
            async with unit_of_work() as uow:
                await webhooks.create(_webhook("a"))
                uow.after_commit(fails)
                uow.after_commit(succeeds)

        with pytest.raises(AfterCommitError) as caught:
            await commits()

        assert ran == ["second"]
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

        async with unit_of_work() as uow:
            uow.after_commit(effect)

        assert ran == ["effect"]

    async def test_a_task_that_outlives_its_unit_opens_its_own(
        self, pg_engine: AsyncEngine
    ) -> None:
        release = asyncio.Event()

        async def late_write() -> None:
            await release.wait()
            await webhooks.create(_webhook("late"))

        async with unit_of_work():
            task = asyncio.create_task(late_write())
        release.set()
        await task

        assert await _committed_ids(pg_engine) == {"late"}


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

        def crossing(name: str, first: str, second: str) -> TransactionBody[None]:
            async def body(uow: UnitOfWork) -> None:
                attempts[name] += 1

                async def effect() -> None:
                    effects.append(name)

                uow.after_commit(effect)
                await uow.execute(_append(first, name))
                if attempts[name] == 1:
                    await both_hold_their_first_row.wait()
                await uow.execute(_append(second, name))

            return body

        async with log_context("deadlock"):
            await asyncio.gather(
                run_in_unit_of_work(crossing("ab", "a", "b")),
                run_in_unit_of_work(crossing("ba", "b", "a")),
            )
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

        async def stale_snapshot(uow: UnitOfWork) -> None:
            attempts.append(len(attempts) + 1)
            await uow.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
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
            await asyncio.gather(run_in_unit_of_work(stale_snapshot), rival())
            assert _conflict_retries() == [SERIALIZATION_FAILURE]

        assert attempts == [1, 2]
        stored = await webhooks.get("a")
        assert stored is not None
        assert stored.message == "from the snapshot"

    async def test_an_error_that_is_not_a_conflict_runs_once_and_propagates(
        self, pg_engine: AsyncEngine
    ) -> None:
        await webhooks.create(_webhook("taken"))
        attempts: list[int] = []
        effects: list[str] = []

        async def duplicate(uow: UnitOfWork) -> None:
            attempts.append(1)

            async def effect() -> None:
                effects.append("effect")

            uow.after_commit(effect)
            await webhooks.create(_webhook("taken"))

        async with log_context("duplicate"):
            with pytest.raises(AlreadyExistsError):
                await run_in_unit_of_work(duplicate)
            assert _conflict_retries() == []

        assert attempts == [1]
        assert effects == []

    async def test_a_committed_body_runs_its_effect_once(self, pg_engine: AsyncEngine) -> None:
        effects: list[str] = []

        async def writes(uow: UnitOfWork) -> str:
            async def effect() -> None:
                effects.append("effect")

            uow.after_commit(effect)
            await webhooks.create(_webhook("a"))
            return "done"

        assert await run_in_unit_of_work(writes) == "done"

        assert effects == ["effect"]
        assert await _committed_ids(pg_engine) == {"a"}

    async def test_a_body_inside_an_open_unit_joins_it_and_is_not_retried_there(
        self, pg_engine: AsyncEngine
    ) -> None:
        await webhooks.create(_webhook("a"))
        await webhooks.create(_webhook("b"))
        both_hold_their_first_row = asyncio.Barrier(2)
        joined: list[bool] = []

        async def outer_unit(first: str, second: str) -> None:
            async with unit_of_work() as outer:

                async def body(uow: UnitOfWork) -> None:
                    joined.append(uow is outer)
                    await uow.execute(_append(first, "x"))
                    await both_hold_their_first_row.wait()
                    await uow.execute(_append(second, "x"))

                await run_in_unit_of_work(body)

        async with log_context("joined"):
            outcomes = await asyncio.gather(
                outer_unit("a", "b"), outer_unit("b", "a"), return_exceptions=True
            )
            assert _conflict_retries() == []

        assert joined == [True, True]
        assert sum(isinstance(outcome, Exception) for outcome in outcomes) == 1
