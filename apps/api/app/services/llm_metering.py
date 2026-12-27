"""The one recorder of model calls: every provider answer is priced, budgeted and written here, once.

Nothing calls it but the places a provider answers: the recorded chat clients
(app.agents.llm.recorded) and the raw provider modules (images, transcription, artifacts, JEV,
embeddings). Whoever asked for the call cannot skip it, and the provider-boundary lint refuses a
client built anywhere else. A call that names no job or user is written anyway, as unattributed,
with an error.

charge_to_budget decides what a call does to the user's allowance: an agent's own steps and an
artifact are charged; summaries, digests, judges, embeddings and every other helper are cost we
carry. Lives here rather than in cost_budget because cost_budget is imported by app.decorators.
"""

import asyncio
from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from http import HTTPStatus
import math
import time
from typing import Annotated, NotRequired, TypedDict, cast

from google.genai.errors import ServerError as GeminiServerError
import httpx
from langchain_core.messages import AIMessage
import openai
from openrouter.errors import (
    BadGatewayResponseError,
    BadRequestResponseError,
    EdgeNetworkTimeoutResponseError,
    ForbiddenResponseError,
    InternalServerResponseError,
    NoResponseError,
    NotFoundResponseError,
    PayloadTooLargeResponseError,
    PaymentRequiredResponseError,
    ProviderOverloadedResponseError,
    RequestTimeoutResponseError,
    ServiceUnavailableResponseError,
    TooManyRequestsResponseError,
    UnauthorizedResponseError,
    UnprocessableEntityResponseError,
)
from pydantic import AliasChoices, BaseModel, BeforeValidator, ConfigDict, Field

from app.agents.llm.exceptions import LLMStallError
from app.agents.llm.prompt_shape import PromptShape, PromptSplit
from app.config.model_pricing import BilledTokens, calculate_audio_cost, calculate_token_cost
from app.config.settings import settings
from app.constants.llm import (
    OPENAI_FAST_PRICE_FACTOR,
    OPENAI_FAST_TIER,
    OPENROUTER_BYOK_KEY,
    OPENROUTER_PROVIDER,
    PROVIDER_NAME_METADATA_KEY,
    UNKNOWN_MODEL_NAME,
    CostChannel,
)
from app.constants.llm_ledger import OWNERLESS_JOBS, LlmJob, LlmStep
from app.constants.log_tags import LogTag
from app.db.repositories.llm_calls import llm_calls_repository, split_lane_thread
from app.models.llm_call_models import (
    CostSource,
    ErrorFamily,
    LLMCallDocument,
    ModelCallSpend,
    call_status,
    carries_usage,
)
from app.services.cost_budget import record_model_call_usage
from app.services.llm_attribution import (
    CallRun,
    CallSubject,
    EnclosingRun,
    agent_of,
    ambient_worker,
    call_run,
    job_of,
    step_of,
    subject_of,
)
from app.services.llm_prompt_cache import explain_cache_use
from app.services.llm_usage_analytics import capture_llm_call
from app.utils.background_tasks import spawn_background_task
from app.utils.hot_path import after_reply_shown
from shared.py.wide_events import ModelContext, current_workflow_execution_id, log

# Exception types per :func:`classify_error_family`. Curated tuples rather than
# message matching, and ordered most-specific-first at the call site.
RATE_LIMIT_ERRORS: tuple[type[BaseException], ...] = (
    TooManyRequestsResponseError,
    openai.RateLimitError,
)
_TIMEOUT_ERRORS: tuple[type[BaseException], ...] = (
    RequestTimeoutResponseError,
    EdgeNetworkTimeoutResponseError,
    openai.APITimeoutError,
    # asyncio.TimeoutError IS TimeoutError on 3.11+, so the invoke seam's own
    # wall-clock ceiling lands here too.
    TimeoutError,
    LLMStallError,
    httpx.TimeoutException,
)
_UNAVAILABLE_ERRORS: tuple[type[BaseException], ...] = (
    InternalServerResponseError,
    BadGatewayResponseError,
    ServiceUnavailableResponseError,
    ProviderOverloadedResponseError,
    NoResponseError,
    GeminiServerError,
    openai.InternalServerError,
    openai.APIConnectionError,
    ConnectionError,
    # Any other transport failure of a raw httpx call: its timeouts are caught above.
    httpx.TransportError,
)
_INVALID_REQUEST_ERRORS: tuple[type[BaseException], ...] = (
    BadRequestResponseError,
    UnprocessableEntityResponseError,
    UnauthorizedResponseError,
    ForbiddenResponseError,
    NotFoundResponseError,
    PayloadTooLargeResponseError,
    openai.BadRequestError,
    openai.UnprocessableEntityError,
    openai.AuthenticationError,
    openai.PermissionDeniedError,
    openai.NotFoundError,
    # Out of credits is our account being wrong, not the upstream being down.
    PaymentRequiredResponseError,
)


#: The caller stopped waiting: a Stop, a deadline, or a consumer that dropped the stream.
_CANCELLATIONS: tuple[type[BaseException], ...] = (asyncio.CancelledError, GeneratorExit)

#: The steps of an agent graph, whose spend rolls up on the run's wide event.
_AGENT_STEPS = frozenset({LlmStep.TOOL_STEP, LlmStep.REPLY})


_Count = int | float | str | None


def mapping_or_none(value: object) -> object:
    """Pass a mapping through; anything else a provider sent in its place reads as absent."""
    return value if isinstance(value, Mapping) else None


class _TokenDetails(BaseModel):
    # LangChain puts the tier before the names of a Fast mode answer's counts.
    cache_read: _Count = Field(
        default=None,
        validation_alias=AliasChoices("cache_read", f"{OPENAI_FAST_TIER}_cache_read"),
    )
    cache_creation: _Count = None
    #: Set by openai_cache_write_patch.
    cache_creation_12h: _Count = None
    reasoning: _Count = Field(
        default=None, validation_alias=AliasChoices("reasoning", f"{OPENAI_FAST_TIER}_reasoning")
    )


class _UsageMetadata(BaseModel):
    """LangChain's normalised usage_metadata: the counts each metering route prices from."""

    model_config = ConfigDict(extra="ignore")

    input_tokens: _Count = None
    output_tokens: _Count = None
    input_token_details: Annotated[_TokenDetails | None, BeforeValidator(mapping_or_none)] = None
    output_token_details: Annotated[_TokenDetails | None, BeforeValidator(mapping_or_none)] = None


class _NativeUsage(BaseModel):
    """A provider's own usage block, under either its native or LangChain's key names."""

    model_config = ConfigDict(extra="ignore")

    prompt_token_count: _Count = None
    input_tokens: _Count = None
    candidates_token_count: _Count = None
    output_tokens: _Count = None
    cached_content_token_count: _Count = None


class _IncompleteDetails(BaseModel):
    reason: object = None


class _ResponseMetadata(BaseModel):
    """The slice of an AIMessage's response_metadata the metering seam reads."""

    model_config = ConfigDict(extra="ignore")

    model_name: object = None
    id: object = None
    finish_reason: object = None
    native_finish_reason: object = None
    status: object = None
    service_tier: object = None
    incomplete_details: Annotated[_IncompleteDetails | None, BeforeValidator(mapping_or_none)] = (
        None
    )
    usage_metadata: Annotated[_NativeUsage | None, BeforeValidator(mapping_or_none)] = None


class _CostDetails(BaseModel):
    upstream_inference_cost: object = None


class _SpendReport(BaseModel):
    """What an OpenRouter usage report states about money."""

    model_config = ConfigDict(extra="ignore")

    cost: object = None
    cost_details: Annotated[_CostDetails | None, BeforeValidator(mapping_or_none)] = None


class TokenUsage(TypedDict):
    """The token counts a call is priced from; the cache counts are parts of input_tokens."""

    input_tokens: int
    output_tokens: int
    cached_tokens: int
    reasoning_tokens: int
    #: Absent where the API has no prompt cache, or reports no writes to it.
    cache_write_tokens: NotRequired[int]
    #: The part of cache_write_tokens written for 12 hours.
    cache_write_12h_tokens: NotRequired[int]


NO_USAGE = TokenUsage(input_tokens=0, output_tokens=0, cached_tokens=0, reasoning_tokens=0)


class _PriorRollup(BaseModel):
    """The running totals earlier steps wrote to the wide event's model block; any may be absent."""

    model_config = ConfigDict(extra="ignore")

    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_tokens: int | None = None
    reasoning_tokens: int | None = None
    cost_usd: float | None = None


class _WideEventModel(BaseModel):
    """The accumulated wide event, read only for the model rollup earlier steps wrote."""

    model_config = ConfigDict(extra="ignore")

    model: _PriorRollup = Field(default_factory=_PriorRollup)


@dataclass(frozen=True)
class LLMCallContext:
    """Everything about a model call that is NOT its price or its token counts.

    call_context fills it from the run the call is made in. Deliberately carries no message
    content: this object becomes an llm_calls row, which stores counts and identifiers only.
    """

    #: The lane label the ``llm_call`` wide event carries, verbatim.
    agent_name: str
    #: Auxiliary work GAIA chose to do, rather than the user's own turn.
    background: bool
    #: Whether this spend counts against the user's allowance (agent-graph work
    #: they asked for) or is auxiliary background COGS (recorded, never charged).
    #: Required, with no default, so every call site states it explicitly.
    charge_to_budget: bool
    #: Whose work it was; None for shared work that is nobody's.
    user_id: str | None = None
    #: The run's own request, which the per-request token ceiling counts by.
    root_request_id: str | None = None
    #: The request the row is booked under; see AgentConfigurable.booked_request_id.
    booked_request_id: str | None = None
    #: The model the provider says answered (``extract_message_model``).
    model_served: str | None = None
    #: The serving UPSTREAM when the response names one — see
    #: ``LLMCallDocument.provider`` for why this is almost always ``None``.
    provider: str | None = None
    #: OpenRouter's generation id (``extract_generation_id``).
    generation_id: str | None = None
    #: The TRUE conversation id when the call site holds one. Falls back to the
    #: id derived from ``thread_id``.
    conversation_id: str | None = None
    #: LangGraph's checkpoint thread, wrapper included.
    thread_id: str | None = None
    workflow_id: str | None = None
    #: Wall time of the provider call, where the seam wraps the invocation.
    duration_ms: int | None = None
    #: Why the provider stopped generating (``extract_finish_reason``).
    finish_reason: str | None = None
    #: The surface this call originated from. Threaded from the request or bot
    #: adapter that started the run — never inferred from the agent name, which
    #: is the same on every surface.
    channel: CostChannel | None = None
    #: Which model step of its run this call was, where an agent graph counts its steps.
    step_index: int | None = None
    #: The conversation log seq the call's chat step answers; see ``resolve_cause_seq``.
    cause_seq: int | None = None
    #: What the call was for: the piece of work, and what it did inside it.
    job: LlmJob = LlmJob.UNATTRIBUTED
    step: LlmStep = LlmStep.UNATTRIBUTED
    #: The lane's provider, for the run's wide event.
    lane_provider: str | None = None
    #: What the request was made of; None for a call that sends no prompt.
    shape: PromptShape | None = None


@dataclass(frozen=True)
class _PricedCall:
    """One model call after pricing, the shared input of the budget, the log line and the ledger row."""

    model_name: str
    usage: TokenUsage
    total_cost: float
    cost_source: CostSource
    #: Why the call failed; None when it succeeded. An error row books no money and no
    #: tokens; it exists so a provider outage reads as a spike in failures rather than
    #: a silent dip in traffic.
    error_family: ErrorFamily | None = None
    #: Seconds of audio an audio model billed; 0 for a token-priced call.
    audio_seconds: float = 0.0


@dataclass(frozen=True)
class CallOwner:
    """What a call site knows of its call that the ambient run may not; each field given wins over the run's."""

    user_id: str | None = None
    conversation_id: str | None = None
    job: LlmJob | None = None
    #: The user asked for this very call, so it is charged like an agent's step.
    charged: bool = False


def call_context(
    subject: CallSubject | None,
    run: EnclosingRun,
    *,
    owner: CallOwner,
    called_tools: bool,
    duration_ms: int,
    shape: PromptShape | None,
) -> LLMCallContext:
    """Describe a call from the run it is made in and what its owner states.

    subject None is a call nothing explains: it is described as far as the run allows, and
    recorded as unattributed.
    """
    charged = owner.charged or (subject is not None and subject.agent_step)
    made_in: CallRun = call_run(run, background=not charged, user_id=owner.user_id)
    step = step_of(subject, called_tools=called_tools)
    # A digest is the agent's own housekeeping, so its row names the agent it ran for.
    names_itself = subject is not None and step is not LlmStep.DIGEST
    return LLMCallContext(
        agent_name=subject.label if subject is not None and names_itself else agent_of(run),
        background=not charged,
        charge_to_budget=charged,
        user_id=made_in.user_id,
        root_request_id=made_in.root_request_id,
        booked_request_id=made_in.booked_request_id,
        conversation_id=owner.conversation_id or made_in.conversation_id,
        thread_id=made_in.thread_id,
        workflow_id=made_in.workflow_id,
        duration_ms=duration_ms,
        channel=made_in.channel,
        step_index=made_in.step_index,
        cause_seq=made_in.cause_seq,
        job=owner.job or job_of(subject, run),
        step=step,
        lane_provider=made_in.provider,
        shape=shape,
    )


@dataclass
class ModelAnswer:
    """What a provider reported about one request; whoever holds the request fills it in as the answer arrives."""

    usage: TokenUsage | None = None
    #: What the provider says it charged; None where it states no price.
    cost: float | None = None
    #: Seconds of audio billed, for an audio model.
    audio_seconds: float | None = None
    #: The counts are ours: the provider reports none.
    estimated: bool = False
    #: The service reports neither usage nor a price.
    reports_nothing: bool = False
    called_tools: bool = False
    #: Served in OpenAI's Fast mode, at its own price.
    fast: bool = False
    model_served: str | None = None
    provider: str | None = None
    generation_id: str | None = None
    finish_reason: str | None = None

    @property
    def arrived(self) -> bool:
        """Whether the provider got as far as reporting what the request used."""
        return self.usage is not None or self.audio_seconds is not None or self.reports_nothing


@dataclass(frozen=True)
class _OpenCall:
    """One request from the moment it is made, with the run it is made in."""

    model_name: str
    subject: CallSubject | None
    run: EnclosingRun
    owner: CallOwner
    started: float

    def context(
        self, *, called_tools: bool = False, shape: PromptShape | None = None
    ) -> LLMCallContext:
        """Describe the call as it stands now, its wall time included."""
        return call_context(
            self.subject,
            self.run,
            owner=self.owner,
            called_tools=called_tools,
            duration_ms=round((time.monotonic() - self.started) * 1000),
            shape=shape,
        )

    async def answered(self, answer: ModelAnswer, shape: PromptShape | None) -> None:
        """Record what the provider reported."""
        context = replace(
            self.context(called_tools=answer.called_tools, shape=shape),
            model_served=answer.model_served,
            provider=answer.provider,
            generation_id=answer.generation_id,
            finish_reason=answer.finish_reason,
        )
        if answer.reports_nothing:
            await record_unpriced_call(model_name=self.model_name, context=context)
        elif answer.audio_seconds is not None:
            await record_audio_call(
                model_name=self.model_name, seconds=answer.audio_seconds, context=context
            )
        else:
            await record_llm_call(
                model_name=self.model_name,
                usage=answer.usage or NO_USAGE,
                provider_cost=answer.cost,
                estimated=answer.estimated,
                fast=answer.fast,
                context=context,
            )


@asynccontextmanager
async def recorded_call(
    model_name: str,
    subject: CallSubject | None = None,
    *,
    owner: CallOwner = CallOwner(),
    shape: Callable[[], PromptShape] | None = None,
) -> AsyncGenerator[ModelAnswer]:
    """Hold one provider request open and write its one row when it answers, fails or is given up on.

    Without a subject the call is what its run says it is. The run is read as the request is made,
    not as it ends. An answer whose usage arrived before its reader failed is still recorded as
    what it cost; shape is measured only for an answer, after it arrived.
    """
    run = EnclosingRun.now()
    call = _OpenCall(model_name, subject or subject_of(run), run, owner, time.monotonic())
    answer = ModelAnswer()
    try:
        yield answer
    except BaseException as error:
        if answer.arrived:
            await call.answered(answer, shape() if shape is not None else None)
        else:
            record_failed_llm_call(model_name=model_name, error=error, context=call.context())
        raise
    await call.answered(answer, shape() if shape is not None else None)


def _build_ledger_document(call: _PricedCall, context: LLMCallContext) -> LLMCallDocument:
    """Assemble one ledger row. Pure — no I/O, so it is directly testable."""
    usage: TokenUsage = call.usage
    lane = split_lane_thread(context.thread_id)
    worker = ambient_worker()
    split: PromptSplit | None = (
        context.shape.split(usage["input_tokens"])
        if context.shape is not None and usage["input_tokens"]
        else None
    )
    return LLMCallDocument(
        created_at=datetime.now(UTC),
        user_id=context.user_id,
        job=context.job,
        step=context.step,
        agent_name=context.agent_name,
        background=context.background,
        charge_to_budget=context.charge_to_budget,
        model_requested=call.model_name,
        model_served=context.model_served,
        provider=context.provider,
        input_tokens=usage["input_tokens"],
        cached_tokens=usage["cached_tokens"],
        cache_write_tokens=usage.get("cache_write_tokens", 0),
        output_tokens=usage["output_tokens"],
        reasoning_tokens=usage["reasoning_tokens"],
        audio_seconds=call.audio_seconds,
        cost_usd=call.total_cost,
        cost_source=call.cost_source,
        tool_schema_tokens=split.tool_schema_tokens if split else None,
        static_prompt_tokens=split.static_prompt_tokens if split else None,
        new_content_tokens=split.new_content_tokens if split else None,
        error_family=call.error_family,
        generation_id=context.generation_id,
        conversation_id=context.conversation_id or lane.conversation_id,
        lane_thread=lane.lane_thread,
        root_request_id=context.booked_request_id,
        workflow_id=context.workflow_id,
        workflow_execution_id=current_workflow_execution_id(),
        job_id=worker.job_id,
        task_name=worker.task_name,
        cause_seq=context.cause_seq,
        channel=context.channel,
        duration_ms=context.duration_ms,
        finish_reason=context.finish_reason,
    )


async def _store(doc: LLMCallDocument, context: LLMCallContext) -> None:
    """Append one row to the llm_calls ledger and mirror the stored row to PostHog, or warn and move on.

    The one place allowed to degrade silently: money is already booked by
    record_model_call_usage and the call is already in the llm_call wide
    event, so a database blip costs only an analytics row (and its event, since
    PostHog mirrors the ledger). Logged as a warning so a gap is measurable.
    """
    if doc.step in _AGENT_STEPS and context.shape is not None and context.thread_id:
        # Ahead of the gate below: the thread's next step must find this one's fingerprint.
        broke = await explain_cache_use(
            context.shape,
            thread_id=context.thread_id,
            agent_name=doc.agent_name,
            input_tokens=doc.input_tokens,
            cached_tokens=doc.cached_tokens,
        )
        doc = doc.model_copy(update={"cache_break": broke})
    await after_reply_shown()
    try:
        stored = await llm_calls_repository.create(doc)
    except Exception as e:
        log.warning(
            f"{LogTag.POSTGRES} llm_calls ledger insert failed — the call is still "
            "priced, budgeted and on the wide event; only its ledger row is missing",
            agent_name=doc.agent_name,
            model=doc.model_requested,
            error=str(e),
            error_type=type(e).__name__,
        )
        return
    capture_llm_call(stored)


def _report_gaps(context: LLMCallContext, model_name: str) -> None:
    """Log a call whose run did not say what it was for or whose it was: a wiring bug at its call site."""
    ownerless = context.user_id is None and context.job not in OWNERLESS_JOBS
    unexplained = context.job is LlmJob.UNATTRIBUTED or context.step is LlmStep.UNATTRIBUTED
    if ownerless or unexplained:
        log.error(
            f"{LogTag.AGENT} model call unattributed — recorded, but its run says too little of it",
            agent_name=context.agent_name,
            model=model_name,
            job=context.job.value,
            step=context.step.value,
            has_user=context.user_id is not None,
        )


def _cost_of(
    model_name: str, table_cost: float | None, *, estimated: bool = False
) -> tuple[float, CostSource]:
    """Return a table price and its source; a model with no price is unpriced and never guessed."""
    if table_cost is not None:
        return table_cost, "estimated" if estimated else "table"
    # A self-hoster's own model has no price here by design; one GAIA Cloud runs is a missing row.
    if settings.deployment.hosted_models:
        log.error(
            f"{LogTag.AGENT} model missing from pricing table — its spend is recorded as unpriced",
            model_name=model_name,
        )
    return 0.0, "unpriced"


async def record_llm_call(
    *,
    model_name: str,
    usage: TokenUsage,
    context: LLMCallContext,
    provider_cost: float | None = None,
    estimated: bool = False,
    fast: bool = False,
) -> float:
    """Price one answered call and record its spend and tokens. Returns the USD cost.

    provider_cost, when reported, is the price; the table prices the rest. A call that reported
    no tokens and no cost is recorded as a no_usage error, never as a free success. estimated
    says the counts are ours, for a provider that reports none; fast, that Fast mode's price applies.
    """
    # Provider cost wins: upstream rates vary >10x (0.030-0.440 USD/M input,
    # measured 2026-08-29), under-stating spend 44% when priced from the table.
    # isfinite guards `inf >= 0.0`; a non-finite cost falls through to the table.
    reported_cost = (
        float(provider_cost)
        if provider_cost is not None and math.isfinite(provider_cost) and provider_cost >= 0.0
        else None
    )
    if not carries_usage(usage["input_tokens"], usage["output_tokens"], reported_cost):
        _record_no_usage(model_name, context)
        return 0.0
    if reported_cost is not None:
        cost, source = reported_cost, cast(CostSource, "provider")
    else:
        priced = calculate_token_cost(
            model_name,
            BilledTokens(
                input_tokens=usage["input_tokens"],
                output_tokens=usage["output_tokens"],
                cached_tokens=usage["cached_tokens"],
                cache_write_tokens=usage.get("cache_write_tokens", 0),
                cache_write_12h_tokens=usage.get("cache_write_12h_tokens", 0),
            ),
        )
        factor = OPENAI_FAST_PRICE_FACTOR if fast else 1.0
        cost, source = _cost_of(
            model_name, None if priced is None else priced.total_cost * factor, estimated=estimated
        )
    return await _record(
        _PricedCall(model_name=model_name, usage=usage, total_cost=cost, cost_source=source),
        context,
    )


async def record_audio_call(*, model_name: str, seconds: float, context: LLMCallContext) -> float:
    """Price one audio-model call by the seconds it billed and record it like a model call.

    A reply that billed no seconds is recorded as a no_usage error, never as a free success.
    """
    if seconds <= 0:
        _record_no_usage(model_name, context)
        return 0.0
    cost, source = _cost_of(model_name, calculate_audio_cost(model_name, seconds))
    return await _record(
        _PricedCall(
            model_name=model_name,
            usage=NO_USAGE,
            total_cost=cost,
            cost_source=source,
            audio_seconds=seconds,
        ),
        context,
    )


async def record_unpriced_call(*, model_name: str, context: LLMCallContext) -> None:
    """Record a call to a service that by design reports neither usage nor a price."""
    await _record(
        _PricedCall(model_name=model_name, usage=NO_USAGE, total_cost=0.0, cost_source="unpriced"),
        context,
    )


def _record_no_usage(model_name: str, context: LLMCallContext) -> None:
    log.error(
        f"{LogTag.AGENT} model call reported no usage and no cost — "
        "its spend is unknown and recorded as a no_usage error",
        agent_name=context.agent_name,
        model=model_name,
        model_served=context.model_served,
    )
    _record_error_row(model_name, "no_usage", context)


def record_failed_llm_call(
    *, model_name: str, error: BaseException, context: LLMCallContext
) -> None:
    """Record one request the provider never finished answering: one row per request, a retry's own included.

    Books no money and no tokens: none were reported, and inventing a number would pollute real
    spend. Never awaits, so a cancelled caller can still record what it gave up on.
    """
    _record_error_row(
        model_name, classify_error_family(error), context, error_type=type(error).__name__
    )


def _record_error_row(
    model_name: str,
    family: ErrorFamily,
    context: LLMCallContext,
    *,
    error_type: str | None = None,
) -> None:
    """Log and ledger one call that booked nothing: no money, no tokens, budget untouched."""
    failed = _PricedCall(
        model_name=model_name,
        # Zeroes so a failure sums alongside the successes without inflating anything.
        usage=NO_USAGE,
        total_cost=0.0,
        # Nothing was priced; "table" is the honest source: no provider figure was reported.
        cost_source="table",
        error_family=family,
    )
    # An error row never charges; its thread's prompt is as the last answered step left it.
    uncharged = replace(context, charge_to_budget=False, shape=None)
    _report_gaps(uncharged, model_name)
    _emit_llm_call(failed, uncharged, error_type=error_type)
    spawn_background_task(
        _store(_build_ledger_document(failed, uncharged), uncharged),
        name="llm_calls_ledger_error_insert",
    )


def _emit_llm_call(
    call: _PricedCall, context: LLMCallContext, *, error_type: str | None = None
) -> None:
    """Log the one llm_call line of a recorded call: the backfill and incident greps read it."""
    usage: TokenUsage = call.usage
    log.info(
        "llm_call",
        llm_event="llm_call",
        status=call_status(call.error_family),
        error_family=call.error_family,
        error_type=error_type,
        job=context.job.value,
        step=context.step.value,
        agent_name=context.agent_name,
        background=context.background,
        model=call.model_name,
        user_id=context.user_id,
        conversation_id=context.conversation_id,
        thread_id=context.thread_id,
        channel=context.channel,
        generation_id=context.generation_id,
        finish_reason=context.finish_reason,
        duration_ms=context.duration_ms,
        step_index=context.step_index,
        input_tokens=usage["input_tokens"],
        cached_tokens=usage["cached_tokens"],
        cache_write_tokens=usage.get("cache_write_tokens", 0),
        output_tokens=usage["output_tokens"],
        reasoning_tokens=usage["reasoning_tokens"],
        cost_usd=call.total_cost,
        cost_source=call.cost_source,
    )


async def _record(call: _PricedCall, context: LLMCallContext) -> float:
    """Write one already-priced call to the log, the ledger and, when charged, the budget windows.

    Ledger insert is spawned, not awaited — nothing downstream depends on it,
    and awaiting would pay chat latency for an analytics write. Fields are
    captured before the spawn, so the row snapshots this call, not whatever
    context the task runs in. The budget write is awaited: the run's next step reads it.
    """
    _report_gaps(context, call.model_name)
    _emit_llm_call(call, context)
    if context.step in _AGENT_STEPS:
        _roll_up(call, context)
    spawn_background_task(
        _store(_build_ledger_document(call, context), context), name="llm_calls_ledger_insert"
    )
    if context.charge_to_budget:
        await _charge(call, context)
    return call.total_cost


async def _charge(call: _PricedCall, context: LLMCallContext) -> None:
    """Book a charged call into the user's budget windows and its request's token ceiling."""
    usage: TokenUsage = call.usage
    try:
        await record_model_call_usage(
            context.user_id,
            ModelCallSpend(
                cost=call.total_cost,
                input_tokens=usage["input_tokens"],
                output_tokens=usage["output_tokens"],
                cached_tokens=usage["cached_tokens"],
                reasoning_tokens=usage["reasoning_tokens"],
            ),
            context.root_request_id,
        )
    except Exception as e:
        # Fail-open: a Redis blip must never fail an already-completed call.
        # record_model_call_usage already fails open per-op; this is the outer backstop.
        log.warning(
            f"{LogTag.AGENT} Cost/token budget recording failed (failing open)",
            error=str(e),
            error_type=type(e).__name__,
        )


def _roll_up(call: _PricedCall, context: LLMCallContext) -> None:
    """Add an agent step to the running totals on its run's wide event."""
    # log.set shallow-merges, so prior totals must be read first.
    prior = _WideEventModel.model_validate(log.get()).model
    usage: TokenUsage = call.usage
    input_tokens = (prior.input_tokens or 0) + usage["input_tokens"]
    output_tokens = (prior.output_tokens or 0) + usage["output_tokens"]
    cached_tokens = (prior.cached_tokens or 0) + usage["cached_tokens"]
    cost = round((prior.cost_usd or 0.0) + call.total_cost, 6)
    log.set(
        model=ModelContext(
            name=call.model_name,
            provider=context.lane_provider or UNKNOWN_MODEL_NAME,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            tokens_used=input_tokens + output_tokens,
            cached_tokens=cached_tokens,
            reasoning_tokens=(prior.reasoning_tokens or 0) + usage["reasoning_tokens"],
            cache_hit_rate=round(cached_tokens / max(input_tokens, 1), 4),
            cost_usd=cost,
            credits_charged=cost,
            agent_name=context.agent_name,
        )
    )


def _first_present(preferred: _Count, fallback: _Count) -> _Count:
    return fallback if preferred is None else preferred


def extract_message_usage(message: AIMessage) -> TokenUsage:
    """Return the token counts of a message's usage metadata; a missing one is 0.

    Reads message.usage_metadata, falling back to response_metadata.usage_metadata
    for providers that only populate that. cached_tokens comes from
    input_token_details.cache_read or cached_content_token_count.
    """
    usage = _UsageMetadata.model_validate(message.usage_metadata or {})
    resp_usage = _ResponseMetadata.model_validate(message.response_metadata or {}).usage_metadata
    native = resp_usage or _NativeUsage()

    input_tokens = int(usage.input_tokens or 0)
    output_tokens = int(usage.output_tokens or 0)
    input_details = usage.input_token_details or _TokenDetails()
    cached_tokens = int(input_details.cache_read or 0)
    reasoning_tokens = int((usage.output_token_details or _TokenDetails()).reasoning or 0)

    # Each field falls back independently — gating the output fallback behind a
    # missing input count once silently dropped output tokens (and their cost).
    # Both provider-native and LangChain-normalised key names are accepted.
    if not input_tokens:
        input_tokens = int(_first_present(native.prompt_token_count, native.input_tokens) or 0)
    if not output_tokens:
        output_tokens = int(
            _first_present(native.candidates_token_count, native.output_tokens) or 0
        )
    if not cached_tokens:
        cached_tokens = int(native.cached_content_token_count or 0)

    return TokenUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_tokens=cached_tokens,
        reasoning_tokens=reasoning_tokens,
        cache_write_tokens=int(input_details.cache_creation or 0),
        cache_write_12h_tokens=int(input_details.cache_creation_12h or 0),
    )


def extract_message_cost(message: AIMessage) -> float | None:
    """Return what this call actually cost per OpenRouter, or None if it did not say.

    Populated only when the request carries usage: {"include": true}; other
    lanes (direct Gemini, sim) never set it and fall back to table pricing.
    """
    return reported_spend(message.response_metadata or {})


def reported_spend(usage: Mapping[str, object]) -> float | None:
    """Return the spend an OpenRouter usage report states, or None when it states none.

    Zero is a real answer (free routes exist). On BYOK, cost is only OpenRouter's
    fee and the upstream bills our key cost_details.upstream_inference_cost, so the
    spend is both, and a BYOK report without that charge states no spend at all.
    """
    report = _SpendReport.model_validate(usage)
    cost = _usd(report.cost)
    if cost is None or usage.get(OPENROUTER_BYOK_KEY) is not True:
        return cost
    upstream = _usd(report.cost_details.upstream_inference_cost) if report.cost_details else None
    return None if upstream is None else cost + upstream


def _usd(raw: object) -> float | None:
    """Parse a reported dollar figure; missing, unparseable, negative or non-finite is None."""
    if raw is None:
        return None
    try:
        value = float(cast(str | float, raw))
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and value >= 0.0 else None


def extract_message_model(message: AIMessage) -> str:
    """Return the model the provider says served this call, or UNKNOWN_MODEL_NAME.

    Requested and served models can diverge (substitution/fallback); the
    ledger records both, so the reply's own account has to be readable here.
    """
    resp_meta = _ResponseMetadata.model_validate(message.response_metadata or {})
    return str(resp_meta.model_name or "") or UNKNOWN_MODEL_NAME


def extract_generation_id(message: AIMessage) -> str | None:
    """Return the upstream generation id for this call, when the provider returned one.

    Resolves cost/routing detail the model name alone doesn't, via
    OpenRouter's generation-metadata endpoint (no extra model call). Without
    it, zero cached tokens is ambiguous — different upstream (no warm
    prefix) vs a broken prompt prefix — and those have opposite fixes.
    """
    resp_meta = _ResponseMetadata.model_validate(message.response_metadata or {})
    return str(resp_meta.id or "") or None


def served_fast(message: AIMessage) -> bool:
    """Whether OpenAI answered in Fast mode; it says so itself, and may serve a request for it at the standard tier."""
    resp_meta = _ResponseMetadata.model_validate(message.response_metadata or {})
    return resp_meta.service_tier == OPENAI_FAST_TIER


def extract_finish_reason(message: AIMessage) -> str | None:
    """Why the provider stopped generating, when the reply says.

    finish_reason is present on the streaming path; on non-streaming it
    stays in generation_info (never reaches an AIMessage), so this falls
    back to the upstream-specific native_finish_reason instead. The Responses
    API has neither: an incomplete reply names its reason, any other its status.
    """
    resp_meta = _ResponseMetadata.model_validate(message.response_metadata or {})
    reason = (
        resp_meta.finish_reason
        or resp_meta.native_finish_reason
        or (resp_meta.incomplete_details.reason if resp_meta.incomplete_details else None)
        or resp_meta.status
    )
    return str(reason) or None if reason else None


def _family_of_status(status: int) -> ErrorFamily:
    """Bucket a refusal seen as its bare HTTP status, on an API called without its SDK."""
    if status == HTTPStatus.TOO_MANY_REQUESTS:
        return "rate_limit"
    return (
        "provider_unavailable" if status >= HTTPStatus.INTERNAL_SERVER_ERROR else "invalid_request"
    )


def classify_error_family(error: BaseException) -> ErrorFamily:
    """Bucket a failed provider call by exception TYPE, never by message text.

    Provider messages embed ids/prompt fragments that change without notice,
    so type gives the handful of actionable buckets. Order matters:
    rate-limit and timeout types are also members of broader unavailability sets.
    """
    if isinstance(error, _CANCELLATIONS):
        return "cancelled"
    if isinstance(error, httpx.HTTPStatusError):
        return _family_of_status(error.response.status_code)
    if isinstance(error, RATE_LIMIT_ERRORS):
        return "rate_limit"
    if isinstance(error, _TIMEOUT_ERRORS):
        return "timeout"
    if isinstance(error, _UNAVAILABLE_ERRORS):
        return "provider_unavailable"
    if isinstance(error, _INVALID_REQUEST_ERRORS):
        return "invalid_request"
    return "other"


def extract_message_provider(message: AIMessage) -> str | None:
    """Return the UPSTREAM that served this call — "Baidu", "StreamLake", "Fireworks".

    Read from response_metadata[PROVIDER_NAME_METADATA_KEY], restored by
    openrouter_provider_name_patch (ChatOpenRouter otherwise stamps the
    literal "openrouter", rejected here as it would homogenize the >10x rate
    spread the field exists to track). None on lanes the patch doesn't cover.
    """
    resp_meta = message.response_metadata or {}
    reported = str(resp_meta.get(PROVIDER_NAME_METADATA_KEY) or "").strip()
    if not reported or reported.lower() == OPENROUTER_PROVIDER:
        return None
    return reported
