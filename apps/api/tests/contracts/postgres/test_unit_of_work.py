"""The unit of work on real Postgres: one transaction, joined by nesting, effects only after commit."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

import app.db.postgresql as postgresql_module
from app.db.repositories.processed_webhooks import ProcessedWebhooksRepository
from app.db.unit_of_work import AfterCommitError, unit_of_work
from app.models.payment_models import ProcessedWebhookDocument

pytestmark = pytest.mark.usefixtures("pg_engine")

webhooks = ProcessedWebhooksRepository()


def _webhook(webhook_id: str) -> ProcessedWebhookDocument:
    return ProcessedWebhookDocument(webhook_id=webhook_id, processed_at=datetime.now(UTC))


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
