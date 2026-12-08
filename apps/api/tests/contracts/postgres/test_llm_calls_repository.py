"""LLMCallsRepository on real Postgres: the llm_calls ledger.

What lands in the row is the point: a field that silently fails to persist is a question nobody
can answer three months later, and a call with no user is still a row, never a dropped write.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.helpers import ensure_postgres_conversation

from app.db.repositories.llm_calls import LLMCallsRepository
from app.models.llm_call_models import LLMCallDocument

USER = "6812f0b3c9a14e2b7d5a91cc"
OTHER = "6812f0b3c9a14e2b7d5a91cd"
CONVERSATION = "8f2a1c4e-0b3d-4a71-9c62-5d8e1f0a7b34"
WORKFLOW = "6812f0b3c9a14e2b7d5a9f05"
EXECUTION = "exec_wf-1_ab12cd34"
METERED_AT = datetime(2026, 8, 29, 12, 0, tzinfo=UTC)

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture
async def repo(make_user: MakeUser) -> LLMCallsRepository:
    for user in (USER, OTHER):
        await make_user(user)
    return LLMCallsRepository()


@pytest.fixture
async def run(repo: LLMCallsRepository, pg_engine: AsyncEngine) -> None:
    """Store USER's conversation, workflow and workflow run that a call can name."""
    await ensure_postgres_conversation(pg_engine, CONVERSATION, USER)
    await _execute(
        pg_engine,
        "INSERT INTO workflows (id, user_id, title, trigger_type, delivery)"
        " VALUES (:workflow, :user, 'w', 'manual', 'silent')",
        workflow=WORKFLOW,
        user=USER,
    )
    await _execute(
        pg_engine,
        "INSERT INTO workflow_executions (execution_id, workflow_id, user_id, started_at)"
        " VALUES (:execution, :workflow, :user, now())",
        execution=EXECUTION,
        workflow=WORKFLOW,
        user=USER,
    )


def _ran(**overrides: object) -> LLMCallDocument:
    """Return a call of USER naming its conversation, workflow and workflow run."""
    fields: dict[str, object] = {
        "user_id": USER,
        "conversation_id": CONVERSATION,
        "workflow_id": WORKFLOW,
        "workflow_execution_id": EXECUTION,
    }
    return _doc(**{**fields, **overrides})


def _doc(**overrides: object) -> LLMCallDocument:
    fields: dict[str, object] = {
        "created_at": METERED_AT,
        "agent_name": "comms_agent",
        "background": False,
        "charge_to_budget": True,
        "model_requested": "deepseek/deepseek-v4-flash",
        "input_tokens": 120,
        "output_tokens": 8,
        "cost_source": "table",
    }
    fields.update(overrides)
    return LLMCallDocument.model_validate(fields)


async def _rows(engine: AsyncEngine, sql: str) -> list[tuple[object, ...]]:
    async with engine.begin() as connection:
        return [tuple(row) for row in (await connection.execute(text(sql))).fetchall()]


async def _execute(engine: AsyncEngine, sql: str, **params: object) -> None:
    async with engine.begin() as connection:
        await connection.execute(text(sql), params)


_RUN_IDS = "SELECT conversation_id, workflow_id, workflow_execution_id FROM llm_calls"


class TestCreate:
    @pytest.mark.usefixtures("run")
    async def test_one_call_becomes_one_row_with_every_field_stored(self, repo, pg_engine):
        await repo.create(
            _ran(
                model_served="deepseek/deepseek-v4",
                provider="fireworks",
                input_tokens=1200,
                cached_tokens=800,
                output_tokens=90,
                reasoning_tokens=40,
                cost_usd=0.0037,
                cost_source="provider",
                generation_id="gen-abc123",
                lane_thread=f"executor_{CONVERSATION}",
                root_request_id="req-1",
                job_id="job-9",
                task_name="run_workflow",
                duration_ms=1843,
            )
        )

        [row] = await _rows(
            pg_engine,
            "SELECT user_id, model_requested, model_served, provider, input_tokens, cached_tokens,"
            " output_tokens, reasoning_tokens, cost_usd, cost_source, generation_id,"
            " conversation_id, lane_thread, root_request_id, workflow_id, workflow_execution_id,"
            " job_id, task_name, duration_ms, created_at, error_family, backfilled FROM llm_calls",
        )
        assert row == (
            USER,
            "deepseek/deepseek-v4-flash",
            "deepseek/deepseek-v4",
            "fireworks",
            1200,
            800,
            90,
            40,
            pytest.approx(0.0037),
            "provider",
            "gen-abc123",
            CONVERSATION,
            f"executor_{CONVERSATION}",
            "req-1",
            WORKFLOW,
            EXECUTION,
            "job-9",
            "run_workflow",
            1843,
            METERED_AT,
            None,
            False,
        )

    async def test_a_system_lane_call_with_no_user_is_still_recorded(self, repo, pg_engine):
        await repo.create(_doc(agent_name="memory_consolidation", background=True))

        assert await _rows(pg_engine, "SELECT user_id, background FROM llm_calls") == [(None, True)]

    async def test_unknown_identifiers_are_stored_as_null(self, repo, pg_engine):
        await repo.create(_doc())

        assert await _rows(
            pg_engine,
            "SELECT workflow_execution_id, conversation_id, job_id, duration_ms FROM llm_calls",
        ) == [(None, None, None, None)]

    async def test_every_call_is_its_own_row_never_an_upsert(self, repo, pg_engine):
        await repo.create(_doc(user_id=USER, conversation_id=CONVERSATION, cost_usd=0.01))
        await repo.create(_doc(user_id=USER, conversation_id=CONVERSATION, cost_usd=0.02))

        assert await _rows(pg_engine, "SELECT count(*) FROM llm_calls") == [(2,)]

    async def test_a_stored_row_reads_back_as_the_same_document(self, repo):
        created = await repo.create(
            _doc(user_id=USER, conversation_id=CONVERSATION, cost_usd=0.0037)
        )

        fetched = await repo.get(created.id)

        assert fetched is not None
        assert fetched == created
        assert fetched.created_at == METERED_AT


class TestBackfillIdempotency:
    """--apply must be safe to re-run: a duplicated history would double every cost total."""

    async def test_re_running_the_same_batch_creates_nothing_the_second_time(self, repo, pg_engine):
        batch = [
            _doc(user_id=USER, cost_usd=0.01, backfilled=True, backfill_key="key-a"),
            _doc(user_id=USER, cost_usd=0.02, backfilled=True, backfill_key="key-b"),
        ]

        first = await repo.insert_backfilled(batch)
        second = await repo.insert_backfilled(batch)

        assert (first, second) == (2, 0)
        assert await _rows(pg_engine, "SELECT count(*) FROM llm_calls") == [(2,)]

    async def test_a_partial_re_run_fills_only_the_gap_and_keeps_the_first_row(
        self, repo, pg_engine
    ):
        await repo.insert_backfilled(
            [_doc(user_id=USER, cost_usd=0.01, backfilled=True, backfill_key="key-a")]
        )

        created = await repo.insert_backfilled(
            [
                _doc(user_id=USER, cost_usd=0.99, backfilled=True, backfill_key="key-a"),
                _doc(user_id=USER, cost_usd=0.02, backfilled=True, backfill_key="key-b"),
            ]
        )

        assert created == 1
        assert await _rows(
            pg_engine, "SELECT backfill_key, cost_usd, backfilled FROM llm_calls ORDER BY 1"
        ) == [("key-a", pytest.approx(0.01), True), ("key-b", pytest.approx(0.02), True)]

    async def test_live_rows_without_a_key_never_conflict(self, repo, pg_engine):
        await repo.insert_backfilled([_doc(user_id=USER), _doc(user_id=USER)])

        assert await _rows(pg_engine, "SELECT count(*) FROM llm_calls") == [(2,)]

    async def test_an_empty_batch_is_not_a_write(self, repo):
        assert await repo.insert_backfilled([]) == 0


@pytest.mark.usefixtures("run")
class TestRunIds:
    """A call names only a conversation and runs of its own user that still exist; the ledger outlives them."""

    async def test_deleting_what_a_call_ran_in_keeps_the_call(self, repo, pg_engine):
        await repo.create(_ran(cost_usd=0.02))

        await _execute(pg_engine, "DELETE FROM workflows WHERE id = :id", id=WORKFLOW)
        await _execute(
            pg_engine, "DELETE FROM conversations WHERE conversation_id = :id", id=CONVERSATION
        )

        assert await _rows(
            pg_engine,
            ("SELECT conversation_id, workflow_id, workflow_execution_id, cost_usd FROM llm_calls"),
        ) == [(None, None, None, pytest.approx(0.02))]

    async def test_a_thread_that_is_no_conversation_is_stored_as_none(self, repo, pg_engine):
        """A brief scout runs its agent under a made-up thread id that names no conversation."""
        await repo.create(_doc(user_id=USER, conversation_id="scout-gmail-u1-ab12cd"))

        assert await _rows(pg_engine, _RUN_IDS) == [(None, None, None)]

    async def test_another_users_conversation_and_runs_are_not_named(self, repo, pg_engine):
        await repo.create(_ran(user_id=OTHER))

        assert await _rows(pg_engine, _RUN_IDS) == [(None, None, None)]

    async def test_a_call_with_no_user_names_no_run(self, repo, pg_engine):
        await repo.create(_ran(user_id=None))

        assert await _rows(pg_engine, _RUN_IDS) == [(None, None, None)]

    async def test_the_database_refuses_an_ownerless_call_naming_a_run(self, repo, pg_engine):
        """The keys go unchecked when user_id is NULL, so the CHECK is what holds an ownerless row."""
        with pytest.raises(IntegrityError, match="run_ids_need_owner"):
            await _execute(
                pg_engine,
                "INSERT INTO llm_calls (id, agent_name, background, charge_to_budget,"
                " model_requested, cost_source, conversation_id)"
                " VALUES ('6812f0b3c9a14e2b7d5a9f99', 'a', false, false, 'm', 'table', :id)",
                id=CONVERSATION,
            )

    async def test_a_backfilled_call_keeps_only_the_runs_still_there(self, repo, pg_engine):
        await repo.insert_backfilled(
            [
                _ran(backfill_key="k1"),
                _doc(user_id=USER, conversation_id="deleted-chat", backfill_key="k2"),
            ]
        )

        assert sorted(await _rows(pg_engine, _RUN_IDS), key=str) == sorted(
            [(CONVERSATION, WORKFLOW, EXECUTION), (None, None, None)], key=str
        )
