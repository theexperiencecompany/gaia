"""The llm_calls ledger write, at the one seam every priced call passes through.

record_llm_call is the single place a model call is priced and recorded, so
it is the single place the ledger row is built. These tests hold the three
things that make the ledger trustworthy: exactly one row per call, carrying the
call's real identity, and never carrying message text — plus the one thing that
makes it safe, which is that a Postgres failure costs a row and never the user's
turn.
"""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import NAMESPACE_URL, uuid5

import httpx
from langchain_core.messages import AIMessage
import openai
from openrouter.errors import (
    BadRequestResponseError,
    RequestTimeoutResponseError,
    ServiceUnavailableResponseError,
    TooManyRequestsResponseError,
)
from pydantic import ValidationError
import pytest

from app.config.model_pricing import TokenCost
from app.config.settings import settings
from app.constants.chat import ConversationSource
from app.constants.llm import (
    AUDIO_TRANSCRIPTION_LABEL,
    PROVIDER_NAME_METADATA_KEY,
    WHISPER_MODEL_NAME,
)
from app.constants.llm_ledger import LlmJob, LlmStep
from app.constants.log_tags import LogTag
from app.db.repositories.llm_calls import llm_calls_repository
from app.models.llm_call_models import LLMCallDocument
from app.services import llm_metering
from app.services.llm_attribution import resolve_channel
from app.services.llm_metering import (
    LLMCallContext,
    TokenUsage,
    classify_error_family,
    extract_finish_reason,
    extract_message_provider,
    record_audio_call,
    record_llm_call,
)
from shared.py.analytics.catalog.agents import AiLlmCallCompleted
from shared.py.wide_events import WorkflowContext, log
from tests.helpers import last_await

CONVERSATION = "8f2a1c4e-0b3d-4a71-9c62-5d8e1f0a7b34"

USAGE = TokenUsage(
    input_tokens=1200,
    output_tokens=90,
    cached_tokens=800,
    reasoning_tokens=40,
    cache_write_tokens=300,
)

CONTEXT = LLMCallContext(
    agent_name="executor_agent",
    background=False,
    charge_to_budget=True,
    model_served="deepseek/deepseek-v4",
    provider="fireworks",
    generation_id="gen-abc123",
    conversation_id=CONVERSATION,
    thread_id=f"executor_{CONVERSATION}",
    workflow_id="wf-1",
    duration_ms=1843,
    finish_reason="stop",
    channel=ConversationSource.WEB,
    user_id="u1",
    root_request_id="own",
    booked_request_id="req-1",
    job=LlmJob.EMAIL_THREAD,
    step=LlmStep.TOOL_STEP,
)


@pytest.fixture(autouse=True)
def _fresh_wide_event() -> None:
    """Start every test from a clean wide-event boundary.

    The ledger reads its worker/workflow attribution from that ContextVar, so a
    stamp left behind by any earlier test in this process would be attributed to
    a call that never ran inside it — which is exactly the mis-attribution these
    tests exist to catch.
    """
    log.reset()


def _served_by(upstream: str) -> AIMessage:
    """Build a reply carrying the upstream name the provider-name patch restores."""
    return AIMessage(content="hi", response_metadata={PROVIDER_NAME_METADATA_KEY: upstream})


async def _drain() -> None:
    """Let the spawned fire-and-forget insert run to completion."""
    for _ in range(3):
        await asyncio.sleep(0)


async def _record(**overrides: Any) -> LLMCallDocument:
    """Run one metered call and return the ledger row it wrote."""
    kwargs: dict[str, Any] = {
        "model_name": "deepseek/deepseek-v4-flash",
        "usage": USAGE,
        "provider_cost": 0.0037,
        "context": CONTEXT,
    }
    kwargs.update(overrides)
    with (
        patch("app.services.llm_metering.record_model_call_usage", new_callable=AsyncMock),
        patch.object(llm_calls_repository, "create", new_callable=AsyncMock) as create,
    ):
        await record_llm_call(**kwargs)
        await _drain()

    create.assert_awaited_once()
    doc = last_await(create).args[0]
    assert isinstance(doc, LLMCallDocument)
    return doc


async def test_one_metered_call_writes_exactly_one_ledger_row() -> None:
    doc = await _record()

    assert doc.user_id == "u1"
    assert doc.agent_name == "executor_agent"


async def test_the_row_carries_the_calls_whole_identity() -> None:
    doc = await _record()

    assert doc.model_dump(exclude={"id", "created_at"}) == {
        "user_id": "u1",
        "job": "email_thread",
        "step": "tool_step",
        "agent_name": "executor_agent",
        "background": False,
        "charge_to_budget": True,
        "model_requested": "deepseek/deepseek-v4-flash",
        "model_served": "deepseek/deepseek-v4",
        "provider": "fireworks",
        "input_tokens": 1200,
        "cached_tokens": 800,
        "cache_write_tokens": 300,
        "output_tokens": 90,
        "reasoning_tokens": 40,
        "tool_schema_tokens": None,
        "static_prompt_tokens": None,
        "new_content_tokens": None,
        "cache_break": None,
        "audio_seconds": 0.0,
        "cost_usd": 0.0037,
        "cost_source": "provider",
        "generation_id": "gen-abc123",
        "conversation_id": CONVERSATION,
        "lane_thread": f"executor_{CONVERSATION}",
        "root_request_id": "req-1",
        "workflow_id": "wf-1",
        "workflow_execution_id": None,
        "job_id": None,
        "task_name": None,
        "cause_seq": None,
        "channel": "web",
        "duration_ms": 1843,
        "finish_reason": "stop",
        "status": "ok",
        "error_family": None,
        # A live row is written once, so it carries no backfill identity.
        "backfill_key": None,
    }


async def test_a_call_inside_a_chat_step_records_the_log_seq_that_caused_it() -> None:
    doc = await _record(context=replace(CONTEXT, cause_seq=41))

    assert doc.cause_seq == 41


async def test_the_row_holds_no_prompt_or_completion_text() -> None:
    """Asserted on the row that actually gets written, not just on the model: the ledger must never become a copy of the conversation."""
    doc = await _record()

    stored = doc.model_dump()
    assert not any(isinstance(value, str) and " " in value for value in stored.values())


async def test_a_table_priced_call_says_so() -> None:
    """cost_source is what makes provider-price coverage measurable; a table guess recorded as a provider price would overstate coverage."""
    with patch(
        "app.services.llm_metering.calculate_token_cost",
        return_value=TokenCost(0.0, 0.0, 0.0, 0.0, 0.25),
    ):
        doc = await _record(provider_cost=None)

    assert doc.cost_source == "table"
    assert doc.cost_usd == 0.25


async def test_a_call_with_no_user_or_conversation_records_nulls_not_placeholders() -> None:
    doc = await _record(
        context=LLMCallContext(
            agent_name="memory_extraction", background=True, charge_to_budget=False
        ),
    )

    assert doc.user_id is None
    assert doc.conversation_id is None
    assert doc.lane_thread is None
    assert doc.root_request_id is None
    assert doc.duration_ms is None
    assert doc.background is True
    assert doc.charge_to_budget is False


async def test_a_ledger_failure_never_fails_the_metered_call() -> None:
    """The one sanctioned silent degrade in this path. The money is already booked in Redis and the call is already on the wide event, so a Postgres blip must cost a row of analytics, not the user's reply."""
    with (
        patch("app.services.llm_metering.record_model_call_usage", new_callable=AsyncMock),
        patch.object(
            llm_calls_repository,
            "create",
            new_callable=AsyncMock,
            side_effect=RuntimeError("db is down"),
        ),
        patch.object(log, "warning") as warned,
    ):
        cost = await record_llm_call(
            model_name="deepseek/deepseek-v4-flash",
            usage=USAGE,
            provider_cost=0.0037,
            context=CONTEXT,
        )
        await _drain()

    assert cost == 0.0037
    # The warning IS the record of the dropped row, so it has to name the call
    # that lost one and the failure that lost it — a bare "insert failed" cannot
    # be attributed to a lane, a model, or a cause.
    warned.assert_called_once()
    message, kwargs = warned.call_args.args[0], warned.call_args.kwargs
    # The whole line, not a substring: the second half is what tells the reader
    # the money was still booked, which is the difference between "we lost a row"
    # and "we lost a charge".
    assert message == (
        f"{LogTag.POSTGRES} llm_calls ledger insert failed — the call is still "
        "priced, budgeted and on the wide event; only its ledger row is missing"
    )
    assert kwargs == {
        "agent_name": "executor_agent",
        "model": "deepseek/deepseek-v4-flash",
        "error": "db is down",
        "error_type": "RuntimeError",
    }


# --- provider attribution ------------------------------------------------------ #


@pytest.mark.parametrize("reported", ["openrouter", "OpenRouter", "", None])
def test_the_aggregators_own_name_is_not_recorded_as_the_upstream(reported: str | None) -> None:
    """OpenRouter routes one model id across upstreams whose rates differ by more than 10x, so provider exists to tell them apart. Recording the aggregator would make every row claim the same provider and answer the question wrong."""
    message = AIMessage(content="hi", response_metadata={PROVIDER_NAME_METADATA_KEY: reported})

    assert extract_message_provider(message) is None


@pytest.mark.parametrize("upstream", ["Baidu", "StreamLake", "Fireworks"])
def test_the_upstream_the_patch_restored_is_recorded_verbatim(upstream: str) -> None:
    """openrouter_provider_name_patch puts the real serving upstream on the reply under PROVIDER_NAME_METADATA_KEY; ChatOpenRouter itself drops it. Reading that key is what turns provider from a column that was always null into the one that makes the >10x per-upstream rate spread queryable."""
    message = AIMessage(content="hi", response_metadata={PROVIDER_NAME_METADATA_KEY: upstream})

    assert extract_message_provider(message) == upstream


def test_a_reply_the_patch_never_stamped_records_no_upstream() -> None:
    """Non-OpenRouter lanes (direct Gemini, the sim lane) never carry the key. Absent is recorded as absent, never guessed from the model id."""
    assert extract_message_provider(AIMessage(content="hi")) is None
    assert extract_message_provider(AIMessage(content="hi", response_metadata={})) is None


async def test_the_ledger_row_records_the_upstream_that_served_the_call() -> None:
    """End to end through the metering seam: the name the patch stamped is what lands in the row, so group by provider over the ledger answers which upstream the money actually went to."""
    doc = await _record(
        context=replace(CONTEXT, provider=extract_message_provider(_served_by("StreamLake")))
    )

    assert doc.provider == "StreamLake"


# workflow_execution_id, job_id and the task name exist only on the wide event's
# ContextVar boundary (ARQ's arq_task, the workflow task), not config.configurable.


async def test_a_call_made_inside_a_worker_task_is_attributed_to_its_job_and_workflow_run() -> None:
    log.reset()
    log.set(
        task="run_workflow",
        job_id="job-9",
        workflow=WorkflowContext(id="wf-1", execution_id="exec_wf-1_ab12cd34"),
    )
    try:
        doc = await _record()
    finally:
        log.reset()

    assert doc.workflow_execution_id == "exec_wf-1_ab12cd34"
    assert doc.job_id == "job-9"
    assert doc.task_name == "run_workflow"


async def test_a_workflow_boundary_with_no_execution_id_yet_records_none() -> None:
    """A workflow event is stamped in stages; a call metered before the execution id lands must record its absence, not an empty-string id."""
    log.reset()
    log.set(task="run_workflow", workflow=WorkflowContext(id="wf-1"))
    try:
        doc = await _record()
    finally:
        log.reset()

    assert doc.workflow_execution_id is None
    assert doc.task_name == "run_workflow"
    assert doc.job_id is None


async def test_a_call_outside_any_boundary_invents_no_worker_identity() -> None:
    """An HTTP request path has no ARQ job and no workflow run. The fields are absent, never a fabricated id."""
    log.reset()
    try:
        doc = await _record()
    finally:
        log.reset()

    assert doc.workflow_execution_id is None
    assert doc.job_id is None
    assert doc.task_name is None


async def test_a_non_mapping_workflow_field_does_not_crash_the_metered_call() -> None:
    """log.set takes arbitrary values, and some call sites stamp workflow=<id string>. Reaching into that for execution_id would raise inside the metering path of a call that already succeeded."""
    log.reset()
    log.set(workflow="wf-1")
    try:
        doc = await _record()
    finally:
        log.reset()

    assert doc.workflow_execution_id is None


async def test_the_ledger_write_is_detached_from_the_users_turn() -> None:
    """The insert is spawned, not awaited: nothing downstream depends on it, and holding a turn open for a Postgres round-trip to write an analytics row would be paying user-visible latency for observability. The task is named so a stuck one is identifiable in a task dump rather than anonymous."""
    with (
        patch("app.services.llm_metering.record_model_call_usage", new_callable=AsyncMock),
        patch("app.services.llm_metering.spawn_background_task") as spawn,
    ):
        await record_llm_call(
            model_name="deepseek/deepseek-v4-flash",
            usage=USAGE,
            provider_cost=0.0037,
            context=CONTEXT,
        )
        spawn.call_args.args[0].close()

    assert spawn.call_args.kwargs["name"] == "llm_calls_ledger_insert"


async def test_the_rows_timestamp_is_timezone_aware_utc() -> None:
    """created_at must be tz-aware: a naive datetime compares wrong against every tz-aware value in the codebase, so a ledger query by time would silently skew by the server's offset."""
    doc = await _record()

    assert doc.created_at.tzinfo is not None
    assert doc.created_at.utcoffset() == timedelta(0)


async def test_a_child_lane_with_no_conversation_id_recovers_it_from_the_thread() -> None:
    """An executor run whose config carries only the wrapped thread still has to join its parent turn in the ledger. Without the fallback its calls land with no conversation and the turn's cost breakdown loses them."""
    doc = await _record(
        context=LLMCallContext(
            agent_name="executor_agent",
            background=False,
            charge_to_budget=True,
            thread_id=f"executor_{CONVERSATION}",
        )
    )

    assert doc.conversation_id == CONVERSATION
    assert doc.lane_thread == f"executor_{CONVERSATION}"


# --- which surface the call came from ------------------------------------------ #


@pytest.mark.parametrize(
    "source", ["web", "desktop", "mobile", "discord", "slack", "telegram", "whatsapp", "imessage"]
)
def test_the_surface_the_turn_came_from_is_recorded_verbatim(source: str) -> None:
    """conversation_source is set by the entry point — the chat endpoint's X-Client-Type header or the bot endpoint's platform — and inherited by every child agent, so an executor call reports its root turn's surface."""
    assert resolve_channel({"conversation_source": source}) == source


def test_a_workflow_run_is_its_own_channel() -> None:
    """Background runs have nobody to attribute a surface to, so they are told apart by what they do carry. A workflow is the one background lane whose cost anyone asks about by name."""
    assert resolve_channel({"source_category": "bg", "workflow_id": "wf-1"}) == "workflow"


@pytest.mark.regression
def test_a_tracked_todo_run_is_its_own_channel() -> None:
    """Regression: tracked-todo runs carry no surface, so 78% of executor spend booked as "system"."""
    assert resolve_channel({"source_category": "bg", "active_todo_id": "todo-1"}) == "todo"


def test_a_turn_in_a_todo_chat_keeps_its_surface() -> None:
    """The user typing in a todo's chat came from a surface; only the run with none is todo spend."""
    assert resolve_channel({"conversation_source": "web", "active_todo_id": "todo-1"}) == "web"


def test_a_workflow_run_on_a_todo_stays_workflow_spend() -> None:
    assert resolve_channel({"workflow_id": "wf-1", "active_todo_id": "todo-1"}) == "workflow"


def test_other_background_work_is_system() -> None:
    assert resolve_channel({"source_category": "bg"}) == "system"


def test_background_work_with_no_surface_is_system() -> None:
    """The documented rule. Live, 11 background rows (memory:*, chatbot) came out null instead — their configurable carries neither a source nor a source_category, so the rule never applied and COGS-by-channel could not account for them at all."""
    assert resolve_channel({}, background=True) == "system"
    assert resolve_channel({"user_id": "u1"}, background=True) == "system"


def test_a_call_inside_an_executor_run_keeps_the_turns_surface() -> None:
    """Live defect: a comms/follow-up call made INSIDE an executor run was labelled system though the turn came from web. The executor opens its own wide-event boundary, and an auxiliary call there gets a bare config — so the surface has to come from the boundary the run stamped, or COGS-by-channel under-counts web on exactly the expensive turns."""
    log.reset()
    log.set(conversation_source="web")
    try:
        assert resolve_channel({}, background=False) == "web"
    finally:
        log.reset()


def test_the_runs_own_configurable_still_wins_over_the_boundary() -> None:
    """The boundary is a fallback, not an override: a nested call that DOES know its own surface must not be relabelled with the enclosing run's."""
    log.reset()
    log.set(conversation_source="web")
    try:
        assert resolve_channel({"conversation_source": "discord"}) == "discord"
    finally:
        log.reset()


def test_a_bag_with_no_surface_at_all_records_none() -> None:
    """Auxiliary one-shots built from a bare {"user_id": ...} config have no originating surface. None is the honest answer, not a default."""
    assert resolve_channel({}) is None
    assert resolve_channel({"user_id": "u1"}) is None


def test_an_explicit_surface_wins_over_the_background_derivation() -> None:
    """A workflow that was kicked off from a real surface keeps that surface — the derivation is a fallback for runs nobody started interactively."""
    assert resolve_channel({"conversation_source": "discord", "workflow_id": "wf-1"}) == "discord"


# --- why the provider stopped -------------------------------------------------- #


def test_the_finish_reason_is_read_from_the_streamed_reply() -> None:
    """ChatOpenRouter merges generation_info into response_metadata on the streaming path, which is every graph call."""
    message = AIMessage(content="hi", response_metadata={"finish_reason": "length"})

    assert extract_finish_reason(message) == "length"


def test_the_native_finish_reason_is_the_fallback() -> None:
    """The non-streaming path leaves finish_reason in generation_info, which never reaches an AIMessage — only the upstream's own value is copied on."""
    message = AIMessage(content="hi", response_metadata={"native_finish_reason": "STOP"})

    assert extract_finish_reason(message) == "STOP"


def test_a_responses_api_reply_records_its_status_or_why_it_ended_incomplete() -> None:
    """Regression: comms moved to the Responses API, which has no finish_reason, and recorded none."""
    completed = AIMessage(content="hi", response_metadata={"status": "completed"})
    cut = AIMessage(
        content="hi",
        response_metadata={
            "status": "incomplete",
            "incomplete_details": {"reason": "max_output_tokens"},
        },
    )

    assert extract_finish_reason(completed) == "completed"
    assert extract_finish_reason(cut) == "max_output_tokens"


def test_a_reply_that_says_nothing_about_stopping_records_none() -> None:
    assert extract_finish_reason(AIMessage(content="hi")) is None
    assert extract_finish_reason(AIMessage(content="hi", response_metadata={})) is None


# Classified by exception TYPE, never message text: provider messages embed model
# ids, request ids and prompt fragments that change without notice.


@pytest.mark.parametrize(
    ("error", "family"),
    [
        (TimeoutError("deadline"), "timeout"),
        (asyncio.CancelledError(), "cancelled"),
        (GeneratorExit(), "cancelled"),
        (ConnectionError("refused"), "provider_unavailable"),
        (ValueError("a bug in our own code"), "other"),
    ],
)
def test_a_failure_is_bucketed_by_its_type(error: BaseException, family: str) -> None:
    assert classify_error_family(error) == family


def test_two_failures_of_one_family_with_different_messages_group_together() -> None:
    """The property that makes the field usable: message text varies per call, the bucket must not."""
    assert classify_error_family(TimeoutError("model X timed out after 30s")) == (
        classify_error_family(TimeoutError("request 9f2a exceeded deadline"))
    )


async def test_a_failed_call_books_no_money_and_no_tokens() -> None:
    """The attempts did burn tokens upstream, but nothing reported them. A guessed number would sit in the same column real spend is summed from."""
    with (
        patch("app.services.llm_metering.record_model_call_usage", new_callable=AsyncMock) as paid,
        patch.object(llm_calls_repository, "create", new_callable=AsyncMock) as create,
    ):
        llm_metering.record_failed_llm_call(
            model_name="deepseek/deepseek-v4-flash",
            error=TimeoutError("no answer"),
            context=replace(CONTEXT, duration_ms=1200),
        )
        await _drain()

    doc = last_await(create).args[0]
    assert doc.status == "error"
    assert doc.error_family == "timeout"
    assert (doc.cost_usd, doc.input_tokens, doc.output_tokens) == (0.0, 0, 0)
    # All four counts, not just the two that are usually non-zero: a cached or
    # reasoning number invented here would be summed as real usage.
    assert (doc.cached_tokens, doc.reasoning_tokens) == (0, 0)
    # Latency to the failure is the whole point — a slow failure and a fast one
    # are different incidents.
    assert doc.duration_ms == 1200
    # The budget and the durable rollup are untouched: nothing was spent.
    paid.assert_not_awaited()


# Provider exception types, instantiated without their constructors: the real
# ones need an httpx response and a parsed body, and the classifier reads only
# the TYPE — which is the whole point of classifying on it rather than on text.
_RATE_LIMITED = TooManyRequestsResponseError.__new__(TooManyRequestsResponseError)
_BAD_REQUEST = BadRequestResponseError.__new__(BadRequestResponseError)
_UPSTREAM_DOWN = ServiceUnavailableResponseError.__new__(ServiceUnavailableResponseError)
_UPSTREAM_TIMEOUT = RequestTimeoutResponseError.__new__(RequestTimeoutResponseError)


def test_a_provider_throttling_us_is_its_own_family() -> None:
    """The one failure that is our fault to fix (back off, spread load) rather than the upstream's — it must not be lumped in with the outages."""
    assert classify_error_family(_RATE_LIMITED) == "rate_limit"


_OPENAI_WIRE = httpx.Request("POST", "https://api.cloudflare.com/client/v4/accounts/a/ai/v1")


def _openai_status_error(error: type[openai.APIStatusError], status: int) -> openai.APIStatusError:
    return error("x", response=httpx.Response(status, request=_OPENAI_WIRE), body=None)


@pytest.mark.parametrize(
    ("error", "family"),
    [
        (_openai_status_error(openai.RateLimitError, 429), "rate_limit"),
        (openai.APITimeoutError(request=_OPENAI_WIRE), "timeout"),
        (openai.APIConnectionError(request=_OPENAI_WIRE), "provider_unavailable"),
        (_openai_status_error(openai.InternalServerError, 500), "provider_unavailable"),
        (_openai_status_error(openai.BadRequestError, 400), "invalid_request"),
        (_openai_status_error(openai.AuthenticationError, 401), "invalid_request"),
        (_openai_status_error(openai.PermissionDeniedError, 403), "invalid_request"),
        (_openai_status_error(openai.NotFoundError, 404), "invalid_request"),
        (_openai_status_error(openai.UnprocessableEntityError, 422), "invalid_request"),
    ],
)
def test_an_openai_wire_failure_is_bucketed_like_its_openrouter_twin(
    error: BaseException, family: str
) -> None:
    """Regression: 260 Workers AI 429s in an hour all counted as failed, none as rate limited."""
    assert classify_error_family(error) == family


def test_a_rejected_request_is_not_an_outage() -> None:
    """A 400 means we sent something wrong; nothing upstream is down. Counting it as unavailability sends an incident response after a bug."""
    assert classify_error_family(_BAD_REQUEST) == "invalid_request"


def test_an_upstream_outage_is_provider_unavailable() -> None:
    assert classify_error_family(_UPSTREAM_DOWN) == "provider_unavailable"


def test_an_upstream_timeout_is_a_timeout_not_an_outage() -> None:
    """Both are unavailability in the broad sense, and the specific answer is the useful one — which is why the checks are ordered."""
    assert classify_error_family(_UPSTREAM_TIMEOUT) == "timeout"


async def test_the_error_row_carries_the_calls_identity_like_any_other() -> None:
    """An error row that could not be filtered by conversation, lane or surface would be a count with nothing to drill into."""
    with (
        patch("app.services.llm_metering.record_model_call_usage", new_callable=AsyncMock),
        patch.object(llm_calls_repository, "create", new_callable=AsyncMock) as create,
    ):
        llm_metering.record_failed_llm_call(
            model_name="deepseek/deepseek-v4-flash",
            error=_RATE_LIMITED,
            context=CONTEXT,
        )
        await _drain()

    doc = last_await(create).args[0]
    assert doc.error_family == "rate_limit"
    assert doc.agent_name == "executor_agent"
    assert doc.conversation_id == CONVERSATION
    assert doc.channel == "web"
    assert doc.model_requested == "deepseek/deepseek-v4-flash"
    # No provider answered, so nothing can claim a provider price.
    assert doc.cost_source == "table"


async def test_a_failed_call_is_never_charged_to_the_user() -> None:
    """Whatever the context said, a call that produced nothing cannot count against an allowance."""
    with (
        patch("app.services.llm_metering.record_model_call_usage", new_callable=AsyncMock) as paid,
        patch.object(llm_calls_repository, "create", new_callable=AsyncMock) as create,
    ):
        llm_metering.record_failed_llm_call(
            model_name="m",
            error=TimeoutError("x"),
            context=replace(CONTEXT, charge_to_budget=True),
        )
        await _drain()

    assert last_await(create).args[0].charge_to_budget is False
    paid.assert_not_awaited()


async def test_a_ledger_failure_on_an_error_row_still_does_not_raise() -> None:
    """The degrade rule applies to error rows too — an outage must not be made worse by the code that records it."""
    with (
        patch.object(
            llm_calls_repository,
            "create",
            new_callable=AsyncMock,
            side_effect=RuntimeError("db is down"),
        ),
        patch.object(log, "warning") as warned,
    ):
        llm_metering.record_failed_llm_call(
            model_name="m", error=TimeoutError("x"), context=CONTEXT
        )
        await _drain()

    warned.assert_called_once()


async def test_the_error_rows_insert_is_named_for_what_it_is() -> None:
    """Named distinctly from the success insert so a stuck or failing error-row task is identifiable in a task dump rather than anonymous."""
    with patch("app.services.llm_metering.spawn_background_task") as spawn:
        llm_metering.record_failed_llm_call(
            model_name="m", error=TimeoutError("x"), context=CONTEXT
        )
        spawn.call_args.args[0].close()

    assert spawn.call_args.kwargs["name"] == "llm_calls_ledger_error_insert"


async def test_the_error_row_is_booked_against_the_user_whose_call_failed() -> None:
    """A failure with no user attached cannot answer "who is this failing for"."""
    with (
        patch.object(llm_calls_repository, "create", new_callable=AsyncMock) as create,
    ):
        llm_metering.record_failed_llm_call(
            model_name="m", error=TimeoutError("x"), context=replace(CONTEXT, user_id="u-42")
        )
        await _drain()

    assert last_await(create).args[0].user_id == "u-42"


# Failed calls emit an llm_call wide event too: live evidence showed 4 failed
# POSTs produced 0 log lines and 2 ledger rows, leaving failures recoverable
# nowhere else.


async def test_a_failed_call_emits_a_wide_event_like_any_other_call() -> None:
    with (
        patch.object(llm_calls_repository, "create", new_callable=AsyncMock),
        patch.object(log, "info") as emitted,
    ):
        llm_metering.record_failed_llm_call(
            model_name="deepseek/deepseek-v4-flash",
            error=TimeoutError("no answer"),
            context=replace(CONTEXT, duration_ms=1200),
        )
        await _drain()

    emitted.assert_called_once()
    fields = emitted.call_args.kwargs
    assert fields["llm_event"] == "llm_call"
    assert fields["status"] == "error"
    assert fields["error_family"] == "timeout"
    assert fields["error_type"] == "TimeoutError"
    assert fields["agent_name"] == "executor_agent"
    assert fields["model"] == "deepseek/deepseek-v4-flash"
    assert fields["user_id"] == "u1"
    assert fields["duration_ms"] == 1200


async def test_the_failure_event_books_no_spend() -> None:
    """It has to be summable alongside the success events without inflating anything — a failed call cost us nothing we can account for."""
    with (
        patch.object(llm_calls_repository, "create", new_callable=AsyncMock),
        patch.object(log, "info") as emitted,
    ):
        llm_metering.record_failed_llm_call(
            model_name="m", error=TimeoutError("x"), context=CONTEXT
        )
        await _drain()

    fields = emitted.call_args.kwargs
    assert fields["cost_usd"] == 0.0
    assert (fields["input_tokens"], fields["output_tokens"]) == (0, 0)


# --- a success row with no usage --------------------------------------------- #
# 2,492 prod rows in 30 days were status ok, model_served unknown, 0 tokens, $0:
# a budget-stopped turn metered as if a model had answered it.

_NO_USAGE = TokenUsage(input_tokens=0, output_tokens=0, cached_tokens=0, reasoning_tokens=0)


@pytest.mark.regression
def test_the_ledger_refuses_a_success_row_that_carries_no_usage_and_no_cost() -> None:
    with pytest.raises(ValidationError, match="no tokens and no cost"):
        LLMCallDocument(
            created_at=datetime.now(UTC),
            agent_name="comms_agent",
            background=False,
            charge_to_budget=True,
            model_requested="gpt-5.6-luna",
            cost_source="table",
        )


@pytest.mark.regression
async def test_a_call_that_reports_no_usage_is_recorded_as_a_loud_error() -> None:
    """Its cost is lost, so it must count as a failure on the ledger and in the error log, never as a free success."""
    with patch.object(log, "error") as errored:
        doc = await _record(usage=_NO_USAGE, provider_cost=None)

    assert doc.status == "error"
    assert doc.error_family == "no_usage"
    assert (doc.user_id, doc.model_requested) == ("u1", "deepseek/deepseek-v4-flash")
    assert (doc.cost_usd, doc.input_tokens, doc.output_tokens) == (0.0, 0, 0)
    errored.assert_called_once_with(
        f"{LogTag.AGENT} model call reported no usage and no cost — "
        "its spend is unknown and recorded as a no_usage error",
        agent_name="executor_agent",
        model="deepseek/deepseek-v4-flash",
        model_served="deepseek/deepseek-v4",
    )


@pytest.mark.parametrize(
    "usage",
    [
        TokenUsage(input_tokens=1200, output_tokens=0, cached_tokens=0, reasoning_tokens=0),
        TokenUsage(input_tokens=0, output_tokens=90, cached_tokens=0, reasoning_tokens=0),
    ],
    ids=["input-only", "output-only"],
)
async def test_either_token_count_alone_is_metered_as_a_success(usage: TokenUsage) -> None:
    doc = await _record(usage=usage, provider_cost=None)

    assert doc.status == "ok"


async def test_a_call_with_no_usage_is_never_charged_to_the_user() -> None:
    with (
        patch(
            "app.services.llm_metering.record_model_call_usage", new_callable=AsyncMock
        ) as charged,
        patch.object(llm_calls_repository, "create", new_callable=AsyncMock),
    ):
        cost = await record_llm_call(
            model_name="gpt-5.6-luna",
            usage=_NO_USAGE,
            provider_cost=None,
            context=CONTEXT,
        )
        await _drain()

    assert cost == 0.0
    charged.assert_not_awaited()


async def test_a_reported_cost_is_metered_even_when_the_token_counts_are_missing() -> None:
    """The provider's own bill is real spend; dropping it for want of token counts would lose money, not a placeholder."""
    doc = await _record(usage=_NO_USAGE, provider_cost=0.002)

    assert doc.status == "ok"
    assert doc.cost_usd == 0.002


# --- the analytics mirror ----------------------------------------------------- #
# PostHog gets one ai:llm_call_completed per ledger row, built from the stored row.

VALID_USER = "6a40d2f0c1b2a3d4e5f60718"


async def _mirror(
    *, user_id: str | None = VALID_USER, create: AsyncMock | None = None
) -> MagicMock:
    """Record one call and return the PostHog client it reported to."""
    posthog = MagicMock()
    ledger = create or AsyncMock(side_effect=lambda doc: doc.model_copy(update={"id": "row-7"}))
    with (
        patch("app.services.analytics_service._get_posthog_client", return_value=posthog),
        patch("app.services.llm_metering.record_model_call_usage", new_callable=AsyncMock),
        patch.object(llm_calls_repository, "create", ledger),
    ):
        await record_llm_call(
            model_name="deepseek/deepseek-v4-flash",
            usage=USAGE,
            provider_cost=0.0037,
            context=replace(CONTEXT, user_id=user_id),
        )
        await _drain()
    return posthog


async def test_every_ledger_row_is_mirrored_by_one_event_keyed_by_the_row() -> None:
    """Keyed by the row id, so a replayed emit collapses while two real calls never do."""
    posthog = await _mirror()

    posthog.capture.assert_called_once()
    call = posthog.capture.call_args.kwargs
    assert call["event"] == AiLlmCallCompleted.event
    assert call["distinct_id"] == VALID_USER
    assert call["uuid"] == str(
        uuid5(NAMESPACE_URL, f"{AiLlmCallCompleted.event}:{VALID_USER}:row-7")
    )
    assert call["properties"]["cost_usd"] == 0.0037


async def test_a_row_the_ledger_never_stored_is_not_reported() -> None:
    """PostHog mirrors the ledger, so an event for a row Postgres refused would be spend with no record behind it."""
    posthog = await _mirror(create=AsyncMock(side_effect=RuntimeError("db is down")))

    posthog.capture.assert_not_called()


@pytest.mark.parametrize("user_id", [None, "system", "not-an-object-id"])
async def test_a_row_with_no_real_user_is_logged_not_sent_to_posthog(user_id: str | None) -> None:
    """A non-user distinct_id becomes a ghost person whose spend joins no funnel."""
    with patch("app.services.llm_usage_analytics.log") as mock_log:
        posthog = await _mirror(user_id=user_id)

    posthog.capture.assert_not_called()
    mock_log.warning.assert_called_once()
    assert mock_log.warning.call_args.kwargs["user_id"] == user_id


async def test_an_audio_call_that_billed_no_seconds_books_no_cost() -> None:
    with (
        patch("app.services.llm_metering.record_model_call_usage", new_callable=AsyncMock) as paid,
        patch.object(llm_calls_repository, "create", new_callable=AsyncMock),
    ):
        cost = await record_audio_call(
            model_name=WHISPER_MODEL_NAME,
            seconds=0.0,
            context=LLMCallContext(
                agent_name=AUDIO_TRANSCRIPTION_LABEL, background=True, charge_to_budget=False
            ),
        )
        await _drain()

    assert cost == 0.0
    paid.assert_not_awaited()


async def test_one_metered_call_emits_exactly_one_llm_call_line_from_the_seam() -> None:
    """Jev's calls reached the ledger with no llm_call line: only two of the seam's callers emitted one."""
    emitted: list[tuple[str, dict[str, Any]]] = []
    with patch.object(log, "info", lambda message, **kw: emitted.append((message, kw))):
        await _record(context=replace(CONTEXT, step_index=3))

    assert emitted == [
        (
            "llm_call",
            {
                "llm_event": "llm_call",
                "status": "ok",
                "error_family": None,
                "error_type": None,
                "job": "email_thread",
                "step": "tool_step",
                "agent_name": "executor_agent",
                "background": False,
                "model": "deepseek/deepseek-v4-flash",
                "user_id": "u1",
                "conversation_id": CONVERSATION,
                "thread_id": f"executor_{CONVERSATION}",
                "channel": "web",
                "generation_id": "gen-abc123",
                "finish_reason": "stop",
                "duration_ms": 1843,
                "step_index": 3,
                "input_tokens": 1200,
                "cached_tokens": 800,
                "cache_write_tokens": 300,
                "output_tokens": 90,
                "reasoning_tokens": 40,
                "cost_usd": 0.0037,
                "cost_source": "provider",
            },
        )
    ]


# --- a model nobody priced ----------------------------------------------------- #


@pytest.mark.regression
async def test_a_model_with_no_price_is_unpriced_with_an_error_and_charges_nobody(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It used to be booked, and charged to the user, at a default about ten times a cheap model's rate."""
    monkeypatch.setattr(settings, "ENV", "production")
    with patch.object(log, "error") as errored:
        doc = await _record(model_name="brand-new-model", provider_cost=None)

    assert (doc.status, doc.cost_source, doc.cost_usd) == ("ok", "unpriced", 0.0)
    assert doc.input_tokens == 1200
    errored.assert_called_once_with(
        f"{LogTag.AGENT} model missing from pricing table — its spend is recorded as unpriced",
        model_name="brand-new-model",
    )


async def test_a_self_hosters_own_model_is_unpriced_without_an_error_per_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ENV", "selfhost")
    with patch.object(log, "error") as errored:
        doc = await _record(model_name="llama3.2", provider_cost=None)

    assert doc.cost_source == "unpriced"
    errored.assert_not_called()


# --- a call nothing explains --------------------------------------------------- #


@pytest.mark.parametrize(
    "gap",
    [
        {"job": LlmJob.UNATTRIBUTED},
        {"step": LlmStep.UNATTRIBUTED},
        {"user_id": None},
    ],
    ids=["no-job", "no-step", "no-user"],
)
async def test_a_call_its_run_does_not_explain_is_recorded_with_an_error(
    gap: dict[str, Any],
) -> None:
    with patch.object(log, "error") as errored:
        doc = await _record(context=replace(CONTEXT, **gap))

    assert doc.cost_usd == 0.0037
    errored.assert_called_once()
    assert "unattributed" in errored.call_args.args[0]


async def test_shared_indexing_work_belongs_to_nobody_and_is_no_error() -> None:
    """The tool catalog is embedded once for every user."""
    with patch.object(log, "error") as errored:
        await _record(
            context=replace(CONTEXT, user_id=None, job=LlmJob.INDEXING, step=LlmStep.EMBEDDING)
        )

    errored.assert_not_called()
