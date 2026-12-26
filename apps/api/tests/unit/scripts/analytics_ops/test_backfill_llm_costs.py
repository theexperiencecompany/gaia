"""Correcting the ledger's past: which prices change and to what, which lost calls return, what is estimated."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, override
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from scripts.analytics_ops import backfill_llm_costs as module
from scripts.analytics_ops.backfill_llm_costs import (
    SAMPLED_STEPS,
    Correction,
    DayEvidence,
    Plan,
    apply,
    corrected,
    estimate,
    main,
    make_plan,
    not_in_ledger,
    rebuilt_row,
    sampled,
    write_snapshot,
)
from scripts.analytics_ops.langfuse_calls import LangfuseCalls, SeenCall

from app.constants.llm_ledger import LlmJob, LlmStep
from app.db.repositories.llm_calls import llm_calls_repository
from app.models.llm_call_models import LLMCallDocument, Repricing

USER = "6a40d2f0c1b2a3d4e5f60718"
CONVERSATION = "8f2a1c4e-0b3d-4a71-9c62-5d8e1f0a7b34"
AT = datetime(2026, 12, 16, 5, tzinfo=UTC)


def _row(number: int = 1, **changed: Any) -> LLMCallDocument:
    return LLMCallDocument.model_validate(
        {
            "id": f"{number:024x}",
            "created_at": AT,
            "user_id": USER,
            "agent_name": "executor_agent",
            "background": False,
            "charge_to_budget": True,
            "model_requested": "gpt-6-luna",
            "input_tokens": 50_000,
            "cached_tokens": 40_000,
            "output_tokens": 1_000,
            "cost_usd": 0.0019,
            "cost_source": "table",
            "duration_ms": 2_000,
            **changed,
        }
    )


def _seen(**changed: Any) -> SeenCall:
    call = SeenCall(
        step=LlmStep.FOLD,
        started_at=AT,
        ended_at=AT + timedelta(seconds=3),
        model="gpt-6-luna",
        agent_name="executor_agent",
        user_id=USER,
        thread_id=f"executor_{CONVERSATION}",
        input_tokens=20_000,
        cached_tokens=0,
        cache_write_tokens=0,
        output_tokens=4_000,
        reasoning_tokens=1_500,
    )
    return replace(call, **changed)


# --- prices ---------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("changed", "cost", "writes"),
    [
        pytest.param({}, 0.00215, 10_000, id="uncached-tokens-were-written"),
        pytest.param(
            {"model_requested": "gpt-5.6-luna", "cost_usd": 0.004}, 0.0045, 10_000, id="comms"
        ),
        pytest.param(
            {
                "input_tokens": 300_000,
                "cached_tokens": 100_000,
                "cost_usd": 0.04275,
            },
            0.05275,
            200_000,
            id="past-the-long-context-price",
        ),
        pytest.param(
            {
                "model_requested": "openai/gpt-6-luna",
                "provider": "OpenAI",
                "cost_source": "provider",
                "cost_usd": 0.0,
                "created_at": datetime(2026, 11, 20, tzinfo=UTC),
            },
            0.00215,
            10_000,
            id="our-own-key-booked-at-nothing",
        ),
        pytest.param(
            {
                "model_requested": "openai/gpt-6-luna",
                "provider": "OpenAI",
                "cost_source": "provider",
                "cost_usd": 0.0,
                "created_at": datetime(2026, 11, 20, tzinfo=UTC),
                "input_tokens": 1_000,
                "cached_tokens": 0,
            },
            0.0006,
            0,
            id="too-short-to-cache",
        ),
        pytest.param(
            {"input_tokens": 1_024, "cached_tokens": 0, "cost_usd": 0.000602},
            0.000628,
            1_024,
            id="just-long-enough-to-cache",
        ),
        pytest.param(
            {
                "model_requested": "gemini-3.1-flash-lite",
                "input_tokens": 10_000,
                "cached_tokens": 0,
                "cost_usd": 0.0014,
            },
            0.004,
            0,
            id="a-price-the-table-had-wrong",
        ),
    ],
)
def test_a_wrong_price_is_corrected(changed: dict[str, Any], cost: float, writes: int) -> None:
    row = _row(**changed)

    assert corrected(row) == Correction(
        id=row.id,
        made_at=row.created_at,
        charged=True,
        was_usd=row.cost_usd,
        was_source=row.cost_source,
        cost_usd=cost,
        cache_write_tokens=writes,
    )


@pytest.mark.parametrize(
    "changed",
    [
        pytest.param({"job": LlmJob.CHAT}, id="the-recorder-wrote-it"),
        pytest.param(
            {"cost_source": "provider", "provider": "OpenAI", "cost_usd": 0.5},
            id="the-provider-stated-it",
        ),
        pytest.param(
            {"cost_source": "provider", "provider": "Baidu", "cost_usd": 0.0},
            id="another-upstream-charged-nothing",
        ),
        pytest.param(
            {
                "cost_source": "provider",
                "provider": "OpenAI",
                "cost_usd": 0.0,
                "created_at": datetime(2026, 12, 3, tzinfo=UTC),
            },
            id="after-own-key-calls-were-priced",
        ),
        pytest.param({"cost_source": "estimated"}, id="an-estimate"),
        pytest.param(
            {
                "model_requested": "@cf/deepseek-ai/deepseek-v4.1-flash-1017",
                "cost_usd": 0.00444,
            },
            id="a-model-that-bills-no-cache-write",
        ),
        pytest.param({"model_requested": "nobody/priced-this"}, id="no-price-in-the-table"),
        pytest.param(
            {
                "model_requested": "whisper-1",
                "input_tokens": 0,
                "cached_tokens": 0,
                "output_tokens": 0,
                "audio_seconds": 12.0,
            },
            id="audio",
        ),
        pytest.param(
            {
                "error_family": "timeout",
                "input_tokens": 0,
                "cached_tokens": 0,
                "output_tokens": 0,
                "cost_usd": 0.0,
            },
            id="a-failed-call",
        ),
        pytest.param({"cached_tokens": 50_000, "cost_usd": 0.001}, id="read-whole-from-the-cache"),
    ],
)
def test_a_price_that_stands_is_left_alone(changed: dict[str, Any]) -> None:
    assert corrected(_row(**changed)) is None


def test_the_old_tables_rounding_is_no_correction() -> None:
    """Prices were kept to six decimals, so almost every row differs in the seventh."""
    row = _row(input_tokens=1_003, cached_tokens=0, output_tokens=7, cost_usd=0.000104)

    assert corrected(row) is None


def test_a_corrected_row_is_not_corrected_again() -> None:
    row = _row()
    price = corrected(row)
    assert price is not None

    stored = row.model_copy(
        update={"cost_usd": price.cost_usd, "cache_write_tokens": price.cache_write_tokens}
    )

    assert corrected(stored) is None


# --- lost calls ------------------------------------------------------------------- #


def test_a_lost_fold_becomes_the_row_it_should_have_written() -> None:
    row = rebuilt_row(_seen())

    assert row.model_dump(exclude_defaults=True, exclude={"backfill_key", "status"}) == {
        "created_at": AT + timedelta(seconds=3),
        "step": LlmStep.FOLD,
        "user_id": USER,
        "agent_name": "executor_agent",
        "background": True,
        "charge_to_budget": False,
        "model_requested": "gpt-6-luna",
        "model_served": "gpt-6-luna",
        "input_tokens": 20_000,
        "cache_write_tokens": 20_000,
        "output_tokens": 4_000,
        "reasoning_tokens": 1_500,
        # 20,000 written at $0.125 and 4,000 out at $0.50 per 1M.
        "cost_usd": pytest.approx(0.0045),
        "cost_source": "table",
        "conversation_id": CONVERSATION,
        "lane_thread": f"executor_{CONVERSATION}",
        "duration_ms": 3_000,
    }
    assert corrected(row) is None


def test_reported_cache_writes_are_kept_as_reported() -> None:
    assert rebuilt_row(_seen(cache_write_tokens=19_997)).cache_write_tokens == 19_997


def test_a_call_with_no_owner_names_no_conversation() -> None:
    """The table refuses a run id with nobody to own it."""
    assert rebuilt_row(_seen(user_id=None)).conversation_id is None


def test_a_model_with_no_price_is_said_to_have_none() -> None:
    row = rebuilt_row(_seen(model="nobody/priced-this"))

    assert (row.cost_source, row.cost_usd) == ("unpriced", 0.0)


def test_one_call_has_one_key_whichever_copy_of_it_is_read() -> None:
    call = _seen()
    copy = replace(call, started_at=AT + timedelta(milliseconds=4))

    assert rebuilt_row(call).backfill_key == rebuilt_row(copy).backfill_key
    keys = {
        rebuilt_row(each).backfill_key
        for each in (
            call,
            replace(call, step=LlmStep.DIGEST),
            replace(call, user_id=None),
            replace(call, model="gpt-5.6-luna"),
            replace(call, input_tokens=20_001),
            replace(call, output_tokens=4_001),
            replace(call, started_at=AT + timedelta(seconds=1)),
        )
    }
    assert len(keys) == 7


def test_a_call_that_did_write_its_row_is_not_added_again() -> None:
    call = _seen()
    written = _row(input_tokens=20_000, cached_tokens=0, output_tokens=4_000, cost_usd=0.004)

    def left(**changed: Any) -> int:
        return len(not_in_ledger([call], [written.model_copy(update=changed)]))

    assert left() == 0
    assert left(created_at=call.ended_at + timedelta(minutes=2)) == 0
    assert left(created_at=call.ended_at + timedelta(minutes=2, seconds=1)) == 1
    assert left(created_at=call.ended_at - timedelta(minutes=2, seconds=1)) == 1
    assert left(input_tokens=20_001) == 1
    assert left(output_tokens=4_001) == 1


def test_a_deleted_accounts_calls_stay_deleted() -> None:
    """Its rows went with it, and one naming it would fail the whole batch."""
    gone = _seen(user_id="6a40d2f0c1b2a3d4e5f60799")

    assert not_in_ledger([gone, _seen(user_id=None)], [_row()]) == [_seen(user_id=None)]


# --- estimates --------------------------------------------------------------------- #


def _day(
    day: int, *, steps: int = 100, share: float = 1.0, folds: int = 0, digests: int = 0, **seen: Any
) -> DayEvidence:
    calls = [_seen(**seen)] * folds + [_seen(step=LlmStep.DIGEST, **seen)] * digests
    return DayEvidence(date(2026, 12, day), steps, share, tuple(calls))


def test_a_partly_covered_day_is_filled_at_its_own_rate() -> None:
    """Half its 100 steps are held, with 10 folds and 4 digests; so the other half had as many."""
    day = _day(16, share=0.5, folds=10, digests=4)
    neighbour = _day(15, folds=90)

    rows = estimate(day, [neighbour, day])

    assert [row.step for row in rows] == [LlmStep.FOLD] * 10 + [LlmStep.DIGEST] * 4


def test_a_day_langfuse_was_down_is_filled_at_its_nearest_covered_days_rate() -> None:
    days = [
        _day(11, folds=99),
        _day(12, folds=10),
        _day(13, folds=20),
        _day(14, share=0.5, folds=10),
        _day(15, share=0.29, folds=29),
        _day(16, share=0.0, steps=250),
        _day(17, folds=5),
    ]

    # Three before it and one after: 45 folds over 350 held steps.
    assert len(estimate(days[5], days)) == round(250 * 45 / 350)
    # Too thin for a rate of its own, yet its held steps are not estimated again.
    assert len(estimate(days[4], days)) == round(71 * 45 / 350)


def test_a_fully_held_day_and_a_ledger_nothing_covers_add_nothing() -> None:
    full = _day(16, folds=10)
    dark = _day(17, share=0.0)

    assert estimate(full, [full, dark]) == []
    assert estimate(dark, [dark]) == []


def test_an_estimate_is_a_real_calls_counts_with_no_owner_spread_over_its_day() -> None:
    small, large = _seen(input_tokens=2_000), _seen(input_tokens=60_000, model="gpt-5.6-luna")
    seen = DayEvidence(date(2026, 12, 18), 100, 0.5, (large, small))

    rows = estimate(seen, [seen])

    assert [(row.input_tokens, row.model_requested) for row in rows] == [
        (2_000, "gpt-6-luna"),
        (60_000, "gpt-5.6-luna"),
    ]
    assert [row.created_at for row in rows] == [
        datetime(2026, 12, 18, 6, tzinfo=UTC),
        datetime(2026, 12, 18, 18, tzinfo=UTC),
    ]
    assert {(row.user_id, row.conversation_id, row.lane_thread) for row in rows} == {
        (None, None, None)
    }
    assert {(row.cost_source, row.charge_to_budget) for row in rows} == {("estimated", False)}
    assert len({row.backfill_key for row in rows}) == 2


def test_an_estimate_run_again_makes_the_same_rows() -> None:
    day = _day(16, share=0.5, folds=3, digests=2)

    keys = [row.backfill_key for row in estimate(day, [day])]

    assert keys == [row.backfill_key for row in estimate(day, [day])]
    assert len(set(keys)) == 5


def test_the_sample_is_agent_steps_only_and_the_same_every_time() -> None:
    steps = [_row(n) for n in range(1, 40)]
    others = [
        _row(100, charge_to_budget=False),
        _row(101, error_family="timeout"),
        _row(102, input_tokens=0, cached_tokens=0),
    ]

    picked = sampled([*steps, *others])

    assert len(picked) == SAMPLED_STEPS
    assert {row.id for row in picked} <= {row.id for row in steps}
    assert picked == sampled([*others, *reversed(steps)])


# --- the plan ------------------------------------------------------------------------ #


class _Langfuse(LangfuseCalls):
    """Holds the steps it is given, and the lost calls."""

    def __init__(self, held: list[SeenCall], lost: list[SeenCall]) -> None:
        super().__init__(httpx.AsyncClient())
        self.held = held
        self.lost_calls = lost

    @override
    async def lost(self, start: datetime, end: datetime) -> list[SeenCall]:
        return [call for call in self.lost_calls if start <= call.started_at < end]

    @override
    async def around(self, start: datetime, end: datetime) -> list[SeenCall]:
        return [call for call in self.held if start <= call.started_at < end]


def _step_seen(row: LLMCallDocument) -> SeenCall:
    return _seen(
        step=None,
        started_at=row.created_at - timedelta(milliseconds=row.duration_ms or 0),
        input_tokens=row.input_tokens,
        output_tokens=row.output_tokens,
    )


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch) -> list[LLMCallDocument]:
    """Stand in for the stored rows; the test fills the list."""
    rows: list[LLMCallDocument] = []

    async def made_between(start: datetime, end: datetime) -> list[LLMCallDocument]:
        return [row for row in rows if start <= row.created_at < end]

    window = (datetime(2026, 12, 16, 3, tzinfo=UTC), datetime(2026, 12, 18, 9, tzinfo=UTC))
    monkeypatch.setattr(llm_calls_repository, "before_recorder", AsyncMock(return_value=window))
    monkeypatch.setattr(llm_calls_repository, "made_between", made_between)
    return rows


async def test_the_plan_covers_every_day_up_to_the_recorder(ledger: list[LLMCallDocument]) -> None:
    held = _row(1, input_tokens=50_001)
    missed = _row(2, input_tokens=50_002)
    down = _row(3, created_at=AT + timedelta(days=1))
    after = _row(4, created_at=datetime(2026, 12, 18, 9, tzinfo=UTC))
    ledger.extend([held, missed, down, after])
    langfuse = _Langfuse([_step_seen(held)], [_seen()])

    plan = await make_plan(langfuse)

    assert [each.id for each in plan.corrections] == [held.id, missed.id, down.id]
    assert [row.step for row in plan.rebuilt] == [LlmStep.FOLD]
    assert [(day.day.day, day.steps, day.covered_share, len(day.lost)) for day in plan.days] == [
        (16, 2, 0.5, 1),
        (17, 1, 0.0, 0),
        (18, 0, 0.0, 0),
    ]
    # One held step had one fold: so one for the step missed that day, one for the next day's.
    assert [row.created_at.day for row in plan.estimated] == [16, 17]


@pytest.mark.regression
async def test_a_run_that_stopped_halfway_is_finished_by_the_next(
    ledger: list[LLMCallDocument],
) -> None:
    """Regression: the calls the first run had added read as never lost, so nothing was estimated from them."""
    held, missed = _row(1, input_tokens=50_001), _row(2, input_tokens=50_002)
    ledger.extend([held, missed])
    # Its reported cache writes are not what an old row's would be inferred to be.
    langfuse = _Langfuse([_step_seen(held)], [_seen(cache_write_tokens=7_000)])
    first = await make_plan(langfuse)
    ledger.extend([*first.rebuilt, *first.estimated[:1]])

    second = await make_plan(langfuse)

    def keys(plan: Plan) -> list[str | None]:
        return [row.backfill_key for row in (*plan.rebuilt, *plan.estimated)]

    assert keys(second) == keys(first)
    assert second.corrections == first.corrections


async def test_a_ledger_the_recorder_always_wrote_needs_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(llm_calls_repository, "before_recorder", AsyncMock(return_value=None))

    assert await make_plan(_Langfuse([], [])) == Plan()


def _plan() -> Plan:
    november = datetime(2026, 11, 20, tzinfo=UTC)
    return Plan(
        corrections=[
            Correction("a" * 24, AT, True, 0.25, "table", 1.0, 9),
            Correction("b" * 24, november, False, 0.0, "provider", 2.0, 7),
        ],
        rebuilt=[rebuilt_row(_seen())],
        estimated=estimate(_day(18, share=0.5, folds=2), [_day(18, share=0.5, folds=2)]),
    )


def test_the_summary_says_what_changes_by_month_and_what_was_charged() -> None:
    assert _plan().summary().splitlines() == [
        "2026-11  repriced 1 rows $0.00 -> $2.00 (charged $0.00 -> $0.00)",
        "2026-12  repriced 1 rows $0.25 -> $1.00 (charged $0.25 -> $1.00)",
        "         estimated fold: 2 rows $0.01",
        "         found fold: 1 rows $0.00",
    ]


def test_the_snapshot_keeps_every_old_price_and_is_never_written_over(tmp_path: Path) -> None:
    path = tmp_path / "prices.jsonl"

    write_snapshot(_plan(), path)

    assert [json.loads(line) for line in path.read_text().splitlines()] == [
        {"id": "a" * 24, "cost_usd": 0.25, "cost_source": "table"},
        {"id": "b" * 24, "cost_usd": 0.0, "cost_source": "provider"},
    ]
    with pytest.raises(FileExistsError):
        write_snapshot(_plan(), path)


async def test_applying_writes_every_correction_in_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "_BATCH", 2)
    plan = _plan()
    with (
        patch.object(llm_calls_repository, "reprice", AsyncMock(side_effect=len)) as prices,
        patch.object(llm_calls_repository, "insert_backfilled", AsyncMock(side_effect=len)) as rows,
    ):
        assert await apply(plan) == (2, 3)

    assert [call.args[0] for call in prices.await_args_list] == [
        [
            Repricing(id="a" * 24, cost_usd=1.0, cache_write_tokens=9),
            Repricing(id="b" * 24, cost_usd=2.0, cache_write_tokens=7),
        ]
    ]
    assert [row for call in rows.await_args_list for row in call.args[0]] == [
        *plan.rebuilt,
        *plan.estimated,
    ]
    assert [len(call.args[0]) for call in rows.await_args_list] == [2, 1]


# --- the command ----------------------------------------------------------------------- #


@pytest.fixture
def _planned(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """Stand in for everything outside the command: Langfuse, Postgres and the plan it reads."""

    async def direct(work: Any) -> None:
        await work

    writes = AsyncMock(return_value=(2, 3))
    monkeypatch.setattr(module, "run_with_postgres", direct)
    monkeypatch.setattr(module, "langfuse_calls", lambda: AsyncMock())
    monkeypatch.setattr(module, "make_plan", AsyncMock(return_value=_plan()))
    monkeypatch.setattr(module, "apply", writes)
    return writes


@pytest.mark.regression
def test_the_command_starts_in_the_image_which_ships_no_posthog_checker(tmp_path: Path) -> None:
    """As a subcommand of analytics_ops it failed on import in the production container."""
    started = subprocess.run(
        [sys.executable, "-m", "scripts.analytics_ops.backfill_llm_costs", "--help"],
        env={**os.environ, "GAIA_REPO_ROOT": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
    )

    assert started.returncode == 0, started.stderr
    assert "--apply SNAPSHOT" in started.stdout


def test_a_run_without_apply_writes_nothing(
    _planned: AsyncMock, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([]) == 0

    _planned.assert_not_awaited()
    shown = capsys.readouterr().out
    assert "2026-12  repriced 1 rows" in shown
    assert "dry run" in shown


def test_apply_saves_the_old_prices_before_it_writes(
    _planned: AsyncMock, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    snapshot = tmp_path / "old.jsonl"
    saved: list[bool] = []

    async def write(_plan: Plan) -> tuple[int, int]:
        saved.append(snapshot.exists())
        return 2, 3

    _planned.side_effect = write

    assert main(["--apply", str(snapshot)]) == 0

    assert saved == [True]
    assert "repriced 2 rows and added 3" in capsys.readouterr().out
