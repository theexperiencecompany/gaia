"""One provider request, from the run it is made in to the row, the log line and the budget it leaves."""

import asyncio
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.runnables.config import set_config_context
import pytest

from app.agents.llm.prompt_shape import PromptShape
from app.config.settings import settings
from app.constants.llm_ledger import CacheBreak, LlmJob, LlmStep
from app.models.llm_call_models import ModelCallSpend
from app.services import llm_metering
from app.services.llm_attribution import CallSubject, calling_with
from app.services.llm_metering import (
    CallOwner,
    ModelAnswer,
    TokenUsage,
    record_llm_call,
    recorded_call,
)
from shared.py.wide_events import log
from tests.model_wire import LedgerRecorder

USER = "6a40d2f0c1b2a3d4e5f60718"
OTHER = "6a40d2f0c1b2a3d4e5f60799"
CONVERSATION = "8f2a1c4e-0b3d-4a71-9c62-5d8e1f0a7b34"
THREAD = f"executor_{CONVERSATION}"

#: A chat step's executor working for a workflow, as its model node's config carries it.
STEP_RUN: RunnableConfig = {
    "configurable": {
        "user_id": USER,
        "conversation_id": CONVERSATION,
        "thread_id": THREAD,
        "root_request_id": "req-1",
        "workflow_id": "wf-1",
        "conversation_source": "telegram",
        "conversation_step": {
            "epoch": 3,
            "batch_start": 5,
            "cause_through": 7,
            "answers": ["m1"],
            "asked": True,
        },
        "agent_name": "executor_agent",
        "provider": "openai",
        "job": "email_thread",
    },
    "metadata": {"llm_label": "executor_agent", "llm_agent_step": True, "langgraph_step": 4},
}
HELPER_RUN: RunnableConfig = {
    **STEP_RUN,
    "metadata": {"llm_label": "follow_up_actions", "llm_agent_step": False},
}
USAGE = TokenUsage(
    input_tokens=10_000,
    output_tokens=200,
    cached_tokens=6_000,
    reasoning_tokens=50,
    cache_write_tokens=3_000,
    cache_write_12h_tokens=1_000,
)
#: 1,000 plain, 6,000 cached, 2,000 written for 30 minutes and 1,000 for 12 hours, 200 out.
COST = (1_000 * 0.10 + 6_000 * 0.01 + 2_000 * 0.125 + 1_000 * 0.25 + 200 * 0.50) / 1_000_000
#: 100 characters of tools, 200 of prompt, 300 of history and 400 of new content.
SHAPE = PromptShape.of(
    [
        SystemMessage("p" * 200),
        HumanMessage("h" * 300),
        AIMessage(""),
        HumanMessage("n" * 400),
    ],
    "t" * 98,
    model="gpt-6-luna",
    cache_key="conv-executor",
)


@pytest.fixture(autouse=True)
def _fresh_wide_event() -> None:
    log.reset()


@pytest.fixture(autouse=True)
def budget() -> Iterator[AsyncMock]:
    with patch.object(llm_metering, "record_model_call_usage", AsyncMock()) as record:
        yield record


@pytest.fixture(autouse=True)
def explained() -> Iterator[AsyncMock]:
    why = AsyncMock(return_value=CacheBreak.TOOLS_CHANGED)
    with patch.object(llm_metering, "explain_cache_use", why) as explain:
        yield explain


async def _answered(
    config: RunnableConfig, answer: ModelAnswer, model: str = "gpt-6-luna", **call: Any
) -> None:
    """Make one call on config, passed to it as LangChain passes it, whose provider reports what answer holds."""

    async def make() -> None:
        with calling_with(config):
            await ask()

    async def ask() -> None:
        async with recorded_call(model, **call) as open_answer:
            vars(open_answer).update(vars(answer))

    with set_config_context(config) as context:
        await asyncio.create_task(make(), context=context)


async def test_a_steps_row_carries_everything_its_run_and_its_provider_said(
    llm_ledger: LedgerRecorder, budget: AsyncMock, explained: AsyncMock
) -> None:
    log.set(job_id="job-9", task="run_workflow")
    answer = ModelAnswer(
        usage=USAGE,
        called_tools=True,
        model_served="gpt-6-luna-2026-12-01",
        provider="OpenAI",
        generation_id="resp_1",
        finish_reason="completed",
    )

    ticks = SimpleNamespace(monotonic=iter([100.0, 101.25]).__next__)
    with patch.object(llm_metering, "time", ticks):
        await _answered(STEP_RUN, answer, shape=lambda: SHAPE)

    row = await llm_ledger.row()
    assert row.model_dump(exclude={"id", "created_at"}) == {
        "job": LlmJob.EMAIL_THREAD,
        "step": LlmStep.TOOL_STEP,
        "user_id": USER,
        "agent_name": "executor_agent",
        "background": False,
        "charge_to_budget": True,
        "model_requested": "gpt-6-luna",
        "model_served": "gpt-6-luna-2026-12-01",
        "provider": "OpenAI",
        "input_tokens": 10_000,
        "cached_tokens": 6_000,
        "cache_write_tokens": 3_000,
        "output_tokens": 200,
        "reasoning_tokens": 50,
        "audio_seconds": 0.0,
        "cost_usd": pytest.approx(COST),
        "cost_source": "table",
        "generation_id": "resp_1",
        "finish_reason": "completed",
        "tool_schema_tokens": 1_000,
        "static_prompt_tokens": 2_000,
        "new_content_tokens": 4_000,
        "cache_break": CacheBreak.TOOLS_CHANGED,
        "error_family": None,
        "conversation_id": CONVERSATION,
        "lane_thread": THREAD,
        "root_request_id": "req-1",
        "workflow_id": "wf-1",
        "workflow_execution_id": None,
        "job_id": "job-9",
        "task_name": "run_workflow",
        "cause_seq": 7,
        "channel": "telegram",
        "duration_ms": 1_250,
        "backfill_key": None,
        "status": "ok",
    }
    budget.assert_awaited_once_with(
        USER,
        ModelCallSpend(
            cost=row.cost_usd,
            input_tokens=10_000,
            output_tokens=200,
            cached_tokens=6_000,
            reasoning_tokens=50,
        ),
        "req-1",
    )
    explained.assert_awaited_once_with(
        SHAPE,
        thread_id=THREAD,
        agent_name="executor_agent",
        input_tokens=10_000,
        cached_tokens=6_000,
    )
    assert log.get()["model"]["provider"] == "openai"


async def test_the_log_line_names_the_call_as_its_row_does(llm_ledger: LedgerRecorder) -> None:
    with patch.object(llm_metering.log, "info") as logged:
        await _answered(STEP_RUN, ModelAnswer(usage=USAGE), shape=lambda: SHAPE)

    [line] = [call.kwargs for call in logged.call_args_list if call.args == ("llm_call",)]
    assert (line["model"], line["step_index"], line["cache_write_tokens"]) == (
        "gpt-6-luna",
        4,
        3_000,
    )
    assert (line["status"], line["error_type"]) == ("ok", None)


async def test_a_helper_in_a_run_is_recorded_beside_it_and_never_charged(
    llm_ledger: LedgerRecorder, budget: AsyncMock, explained: AsyncMock
) -> None:
    await _answered(HELPER_RUN, ModelAnswer(usage=USAGE), shape=lambda: SHAPE)

    row = await llm_ledger.row()
    assert (row.agent_name, row.step, row.job) == (
        "follow_up_actions",
        LlmStep.FOLLOW_UPS,
        LlmJob.EMAIL_THREAD,
    )
    assert (row.background, row.charge_to_budget, row.channel) == (True, False, "telegram")
    budget.assert_not_awaited()
    # Only an agent's step reuses its thread's prompt.
    explained.assert_not_awaited()
    assert row.cache_break is None
    assert "model" not in log.get()


async def test_the_day_review_is_booked_to_us_and_still_bounded(
    llm_ledger: LedgerRecorder, budget: AsyncMock
) -> None:
    review: RunnableConfig = {
        **STEP_RUN,
        "configurable": {**STEP_RUN["configurable"], "job": "day_review"},
    }
    await _answered(review, ModelAnswer(usage=USAGE), shape=lambda: SHAPE)

    row = await llm_ledger.row()
    assert (row.job, row.charge_to_budget, row.user_id) == (LlmJob.DAY_REVIEW, False, USER)
    # Nobody's budget, but the run's own token ceiling still counts it.
    (charged, _spend, request), _ = budget.await_args_list[0]
    assert charged is None
    assert request == STEP_RUN["configurable"]["root_request_id"]


async def test_background_work_from_no_surface_is_the_systems(llm_ledger: LedgerRecorder) -> None:
    await _answered(
        {"configurable": {"user_id": USER}},
        ModelAnswer(usage=USAGE),
        subject=CallSubject("memory:extract"),
    )

    assert (await llm_ledger.row()).channel == "system"


async def test_what_the_call_site_knows_wins_over_the_run(llm_ledger: LedgerRecorder) -> None:
    owner = CallOwner(
        user_id=OTHER, conversation_id="another-chat", job=LlmJob.INDEXING, charged=True
    )

    await _answered(
        STEP_RUN,
        ModelAnswer(usage=USAGE),
        subject=CallSubject("create_artifact"),
        owner=owner,
    )

    row = await llm_ledger.row()
    assert (row.user_id, row.conversation_id, row.job, row.charge_to_budget, row.background) == (
        OTHER,
        "another-chat",
        LlmJob.INDEXING,
        True,
        False,
    )
    assert (row.agent_name, row.step) == ("create_artifact", LlmStep.ARTIFACT)


async def test_a_digest_is_booked_to_the_agent_it_ran_for(llm_ledger: LedgerRecorder) -> None:
    config: RunnableConfig = {
        **STEP_RUN,
        "metadata": {"llm_label": "executor_agent", "langgraph_node": "tools"},
    }

    await _answered(config, ModelAnswer(usage=USAGE))

    row = await llm_ledger.row()
    assert (row.step, row.agent_name, row.charge_to_budget) == (
        LlmStep.DIGEST,
        "executor_agent",
        False,
    )


# --- what a provider did not say -------------------------------------------------- #


async def test_a_call_with_no_prompt_or_no_input_count_has_no_split(
    llm_ledger: LedgerRecorder, explained: AsyncMock
) -> None:
    await _answered(STEP_RUN, ModelAnswer(usage=USAGE))

    row = await llm_ledger.row()
    assert (row.tool_schema_tokens, row.static_prompt_tokens, row.new_content_tokens) == (
        None,
        None,
        None,
    )
    explained.assert_not_awaited()


async def test_an_input_too_small_to_share_out_still_says_so(llm_ledger: LedgerRecorder) -> None:
    usage = TokenUsage(input_tokens=1, output_tokens=1, cached_tokens=0, reasoning_tokens=0)

    await _answered(STEP_RUN, ModelAnswer(usage=usage), shape=lambda: SHAPE)

    assert (await llm_ledger.row()).tool_schema_tokens == 0


async def test_a_reply_with_no_cache_write_counts_is_priced_as_plain_input(
    llm_ledger: LedgerRecorder,
) -> None:
    usage = TokenUsage(input_tokens=1_000, output_tokens=0, cached_tokens=0, reasoning_tokens=0)

    with patch.object(llm_metering.log, "info") as logged:
        await _answered(STEP_RUN, ModelAnswer(usage=usage))

    row = await llm_ledger.row()
    assert (row.cache_write_tokens, row.cost_usd) == (0, 0.0001)
    [line] = [call.kwargs for call in logged.call_args_list if call.args == ("llm_call",)]
    assert line["cache_write_tokens"] == 0


async def test_writes_with_no_lifetime_are_priced_at_the_default_one(
    llm_ledger: LedgerRecorder,
) -> None:
    usage = TokenUsage(
        input_tokens=3_000,
        output_tokens=0,
        cached_tokens=0,
        reasoning_tokens=0,
        cache_write_tokens=3_000,
    )

    await _answered(STEP_RUN, ModelAnswer(usage=usage))

    assert (await llm_ledger.row()).cost_usd == 0.000375


async def test_a_helper_with_a_job_of_its_own_keeps_it_inside_a_run(
    llm_ledger: LedgerRecorder,
) -> None:
    await _answered(STEP_RUN, ModelAnswer(usage=USAGE), subject=CallSubject("memory:extract"))

    assert (await llm_ledger.row()).job is LlmJob.MEMORY


async def test_counts_of_our_own_are_said_to_be_estimates(llm_ledger: LedgerRecorder) -> None:
    await _answered(HELPER_RUN, ModelAnswer(usage=USAGE, estimated=True))

    row = await llm_ledger.row()
    assert (row.cost_source, row.cost_usd) == ("estimated", pytest.approx(COST))


async def test_a_service_that_reports_nothing_is_recorded_as_unpriced(
    llm_ledger: LedgerRecorder,
) -> None:
    await _answered(HELPER_RUN, ModelAnswer(reports_nothing=True), model="hosted-image")

    row = await llm_ledger.row()
    assert (row.status, row.cost_source, row.cost_usd, row.model_requested) == (
        "ok",
        "unpriced",
        0.0,
        "hosted-image",
    )


@pytest.mark.parametrize(
    "answer",
    [ModelAnswer(usage=USAGE), ModelAnswer(audio_seconds=12.0)],
    ids=["tokens", "audio"],
)
async def test_a_model_with_no_price_is_unpriced_and_reported_by_name(
    llm_ledger: LedgerRecorder, answer: ModelAnswer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "ENV", "production")
    with patch.object(llm_metering.log, "error") as errored:
        await _answered(HELPER_RUN, answer, model="nobody/priced-this")

    row = await llm_ledger.row()
    assert (row.cost_source, row.cost_usd) == ("unpriced", 0.0)
    [reported] = errored.call_args_list
    assert "missing from pricing table" in reported.args[0]
    assert reported.kwargs == {"model_name": "nobody/priced-this"}


async def test_audio_is_priced_by_the_second(llm_ledger: LedgerRecorder) -> None:
    await _answered(HELPER_RUN, ModelAnswer(audio_seconds=12.0), model="whisper-1")

    row = await llm_ledger.row()
    assert (row.audio_seconds, row.cost_source, row.cost_usd) == (12.0, "table", 0.0012)


async def test_an_estimate_is_only_ever_claimed(llm_ledger: LedgerRecorder) -> None:
    """Called without saying whose counts they are, they are the provider's."""
    context = llm_metering.LLMCallContext(
        agent_name="chatbot", background=True, charge_to_budget=False, user_id=USER
    )

    await record_llm_call(model_name="gpt-6-luna", usage=USAGE, context=context)

    assert (await llm_ledger.row()).cost_source == "table"


# --- calls nothing explains -------------------------------------------------------- #


async def test_an_unattributed_call_is_recorded_and_reported_with_its_model(
    llm_ledger: LedgerRecorder,
) -> None:
    with patch.object(llm_metering.log, "error") as errored:
        await _answered({}, ModelAnswer(usage=USAGE))

    row = await llm_ledger.row()
    assert (row.job, row.step, row.agent_name, row.user_id) == (
        LlmJob.UNATTRIBUTED,
        LlmStep.UNATTRIBUTED,
        "unknown",
        None,
    )
    [reported] = errored.call_args_list
    assert reported.kwargs == {
        "agent_name": "unknown",
        "model": "gpt-6-luna",
        "job": "unattributed",
        "step": "unattributed",
        "has_user": False,
    }


# --- requests that fail ------------------------------------------------------------ #


async def _failed(config: RunnableConfig, error: BaseException, **call: Any) -> None:
    async def make() -> None:
        async with recorded_call("gpt-6-luna", **call):
            raise error

    with set_config_context(config) as context, pytest.raises(type(error)):
        await asyncio.create_task(make(), context=context)


async def test_a_failed_step_is_an_error_row_that_costs_and_explains_nothing(
    llm_ledger: LedgerRecorder, budget: AsyncMock, explained: AsyncMock
) -> None:
    with patch.object(llm_metering.log, "info") as logged:
        await _failed(STEP_RUN, TimeoutError(), shape=lambda: SHAPE)

    row = await llm_ledger.row()
    assert (row.status, row.error_family, row.cost_usd, row.input_tokens) == (
        "error",
        "timeout",
        0.0,
        0,
    )
    assert (row.step, row.charge_to_budget, row.user_id) == (LlmStep.REPLY, False, USER)
    assert row.duration_ms is not None
    budget.assert_not_awaited()
    explained.assert_not_awaited()
    [line] = [call.kwargs for call in logged.call_args_list if call.args == ("llm_call",)]
    assert (line["status"], line["error_type"]) == ("error", "TimeoutError")


async def test_a_step_that_reported_no_usage_leaves_its_threads_prompt_unexplained(
    llm_ledger: LedgerRecorder, explained: AsyncMock
) -> None:
    """Its row has no counts to compare, and the next step must meet the last answered one's."""
    silent = TokenUsage(input_tokens=0, output_tokens=0, cached_tokens=0, reasoning_tokens=0)

    await _answered(STEP_RUN, ModelAnswer(usage=silent), shape=lambda: SHAPE)

    assert (await llm_ledger.row()).error_family == "no_usage"
    explained.assert_not_awaited()


async def test_an_unattributed_failure_is_reported_with_its_model(
    llm_ledger: LedgerRecorder,
) -> None:
    with patch.object(llm_metering.log, "error") as errored:
        await _failed({}, TimeoutError())

    await llm_ledger.row()
    assert errored.call_args.kwargs["model"] == "gpt-6-luna"


async def test_an_answer_its_reader_then_failed_on_is_still_paid_for(
    llm_ledger: LedgerRecorder,
) -> None:
    async def make() -> None:
        async with recorded_call("gpt-6-luna", shape=lambda: SHAPE) as answer:
            answer.usage = USAGE
            raise ValueError("the reader could not use it")

    with set_config_context(STEP_RUN) as context, pytest.raises(ValueError, match="could not use"):
        await asyncio.create_task(make(), context=context)

    row = await llm_ledger.row()
    assert (row.status, row.input_tokens, row.static_prompt_tokens) == ("ok", 10_000, 2_000)


async def test_a_reader_failing_on_an_answer_with_no_prompt_keeps_its_own_error(
    llm_ledger: LedgerRecorder,
) -> None:
    async def make() -> None:
        async with recorded_call("gpt-6-luna") as answer:
            answer.usage = USAGE
            raise ValueError("the reader could not use it")

    with set_config_context(STEP_RUN) as context, pytest.raises(ValueError, match="could not use"):
        await asyncio.create_task(make(), context=context)

    assert (await llm_ledger.row()).status == "ok"


def _refused(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "https://provider.test")
    return httpx.HTTPStatusError(
        "refused", request=request, response=httpx.Response(status, request=request)
    )


@pytest.mark.parametrize(
    ("error", "family"),
    [
        (_refused(429), "rate_limit"),
        (_refused(500), "provider_unavailable"),
        (_refused(503), "provider_unavailable"),
        (_refused(499), "invalid_request"),
        (_refused(401), "invalid_request"),
        (httpx.ReadTimeout("slow"), "timeout"),
        (httpx.ConnectError("down"), "provider_unavailable"),
    ],
    ids=["429", "500", "503", "499", "401", "read-timeout", "connect"],
)
async def test_an_api_called_without_its_sdk_fails_into_the_same_families(
    llm_ledger: LedgerRecorder, error: httpx.HTTPError, family: str
) -> None:
    """JEV, the embedder, the image Worker and the key probe all speak plain httpx."""
    await _failed(HELPER_RUN, error)

    assert (await llm_ledger.row()).error_family == family


# --- the run's totals ----------------------------------------------------------------- #


async def test_the_runs_totals_keep_cheap_steps_and_an_exact_hit_rate() -> None:
    """A step costs fractions of a cent, and the cache rate is what a prompt change is judged by."""
    usage = TokenUsage(
        input_tokens=30_011, output_tokens=1, cached_tokens=20_000, reasoning_tokens=0
    )

    await _answered(STEP_RUN, ModelAnswer(usage=usage, cost=0.00000149))

    totals = log.get()["model"]
    assert totals["cost_usd"] == 0.000001
    assert totals["cache_hit_rate"] == 0.6664


async def test_the_hit_rate_of_a_single_token_is_whole() -> None:
    usage = TokenUsage(input_tokens=1, output_tokens=1, cached_tokens=1, reasoning_tokens=0)

    await _answered(STEP_RUN, ModelAnswer(usage=usage))

    assert log.get()["model"]["cache_hit_rate"] == 1.0
