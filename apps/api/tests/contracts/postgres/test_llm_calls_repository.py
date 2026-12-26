"""LLMCallsRepository on real Postgres: the llm_calls ledger.

What lands in the row is the point: a field that silently fails to persist is a question nobody
can answer three months later, and a call with no user is still a row, never a dropped write.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.helpers import ensure_postgres_conversation

from app.constants.llm_ledger import CacheBreak, LlmJob, LlmStep
from app.db.repositories.llm_calls import LLMCallsRepository
from app.models.llm_call_models import LLMCallDocument, Repricing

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
            " job_id, task_name, duration_ms, created_at, error_family FROM llm_calls",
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
            Decimal("0.0037"),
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
        )

    async def test_what_the_call_was_for_and_what_it_sent_are_stored(self, repo, pg_engine):
        await repo.create(
            _doc(
                job=LlmJob.EMAIL_THREAD,
                step=LlmStep.TOOL_STEP,
                input_tokens=9_000,
                cached_tokens=5_000,
                cache_write_tokens=3_000,
                tool_schema_tokens=4_000,
                static_prompt_tokens=2_000,
                new_content_tokens=700,
                cache_break=CacheBreak.HISTORY_REWRITTEN,
            )
        )

        assert await _rows(
            pg_engine,
            "SELECT job, step, cache_write_tokens, tool_schema_tokens, static_prompt_tokens,"
            " new_content_tokens, cache_break FROM llm_calls",
        ) == [("email_thread", "tool_step", 3_000, 4_000, 2_000, 700, "history_rewritten")]

    @pytest.mark.parametrize(
        "named",
        [
            *({"job": job} for job in LlmJob),
            *({"step": step} for step in LlmStep),
            *({"cache_break": why} for why in CacheBreak),
            {"cost_source": "estimated"},
            {"cost_source": "unpriced"},
            {"error_family": "cancelled"},
        ],
        ids=str,
    )
    async def test_the_database_takes_every_word_the_recorder_can_write(self, repo, named):
        """A word its CHECK does not know would lose the row, and only a warning would say so."""
        stored = await repo.create(_doc(**named))

        assert stored.model_dump(include=set(named)) == named

    @pytest.mark.regression
    async def test_a_cost_is_stored_as_the_decimal_it_means(self, repo, pg_engine):
        """A float was stored with its whole binary expansion, 0.0058716999999999996626."""
        stored = await repo.create(_doc(cost_usd=0.0058717))
        await repo.insert_backfilled([_doc(cost_usd=0.1 + 0.2, backfill_key="k")])

        costs = "SELECT cost_usd::text FROM llm_calls ORDER BY cost_usd"
        assert await _rows(pg_engine, costs) == [("0.0058717",), ("0.3",)]

        await repo.reprice([Repricing(id=stored.id, cost_usd=1.2642e-05, cache_write_tokens=0)])

        assert await _rows(pg_engine, costs) == [("0.000012642",), ("0.3",)]
        assert (await repo.get(stored.id)).cost_usd == 1.2642e-05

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
            _doc(user_id=USER, cost_usd=0.01, backfill_key="key-a"),
            _doc(user_id=USER, cost_usd=0.02, backfill_key="key-b"),
        ]

        first = await repo.insert_backfilled(batch)
        second = await repo.insert_backfilled(batch)

        assert (first, second) == (2, 0)
        assert await _rows(pg_engine, "SELECT count(*) FROM llm_calls") == [(2,)]

    async def test_a_partial_re_run_fills_only_the_gap_and_keeps_the_first_row(
        self, repo, pg_engine
    ):
        await repo.insert_backfilled([_doc(user_id=USER, cost_usd=0.01, backfill_key="key-a")])

        created = await repo.insert_backfilled(
            [
                _doc(user_id=USER, cost_usd=0.99, backfill_key="key-a"),
                _doc(user_id=USER, cost_usd=0.02, backfill_key="key-b"),
            ]
        )

        assert created == 1
        assert await _rows(
            pg_engine, "SELECT backfill_key, cost_usd FROM llm_calls ORDER BY 1"
        ) == [("key-a", Decimal("0.01")), ("key-b", Decimal("0.02"))]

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
        ) == [(None, None, None, Decimal("0.02"))]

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


class TestCorrectingThePast:
    """What the cost backfill reads and rewrites."""

    async def test_the_past_ends_where_the_recorder_begins(self, repo):
        for minutes, job in ((0, None), (5, None), (9, LlmJob.CHAT), (12, LlmJob.CHAT)):
            await repo.create(_doc(created_at=METERED_AT + timedelta(minutes=minutes), job=job))

        assert await repo.before_recorder() == (METERED_AT, METERED_AT + timedelta(minutes=9))

    async def test_before_the_recorder_writes_the_past_reaches_to_now(self, repo):
        await repo.create(_doc())

        first, until = await repo.before_recorder()

        assert first == METERED_AT
        assert abs(until - datetime.now(UTC)) < timedelta(minutes=5)

    async def test_a_ledger_with_no_older_call_has_no_past(self, repo):
        assert await repo.before_recorder() is None

        await repo.create(_doc(job=LlmJob.CHAT))

        assert await repo.before_recorder() is None

    async def test_every_users_calls_of_the_window_come_back(self, repo):
        made = [
            await repo.create(_doc(created_at=METERED_AT + timedelta(hours=hours), user_id=user))
            for hours, user in ((2, USER), (0, OTHER), (3, USER), (-1, USER))
        ]

        found = await repo.made_between(METERED_AT, METERED_AT + timedelta(hours=3))

        assert sorted(found, key=lambda row: row.created_at) == [made[1], made[0]]

    async def test_repricing_changes_the_price_of_the_calls_named_and_nothing_else(self, repo):
        free, dear, other = [
            await repo.create(_doc(user_id=USER, cost_usd=cost, cost_source=source))
            for cost, source in ((0.0, "provider"), (0.01, "table"), (0.02, "provider"))
        ]

        corrected = await repo.reprice(
            [
                Repricing(id=free.id, cost_usd=0.000000123, cache_write_tokens=90),
                Repricing(id=dear.id, cost_usd=0.5, cache_write_tokens=0),
                Repricing(id="f" * 24, cost_usd=1.0, cache_write_tokens=1),
            ]
        )

        assert corrected == 2
        assert await repo.get(free.id) == free.model_copy(
            update={"cost_usd": 0.000000123, "cache_write_tokens": 90, "cost_source": "table"}
        )
        assert await repo.get(dear.id) == dear.model_copy(update={"cost_usd": 0.5})
        assert await repo.get(other.id) == other

    async def test_repricing_nothing_is_not_a_write(self, repo):
        assert await repo.reprice([]) == 0
