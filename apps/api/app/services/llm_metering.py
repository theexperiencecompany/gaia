"""Pricing and recording for a single model call — the one write both metering routes share.

Two seams produce LLM spend and neither can see the other: LLMAccountingMiddleware
charges the user's day/month budget for everything run through an agent graph
(also passing root_request_id for the per-request token ceiling); ainvoke_structured
records auxiliary one-shot calls (memory, follow-ups, onboarding, workflow
generation) for COGS observability only (charge_to_budget=False), since
background work must never consume the user's allowance.

Both call record_llm_call, so pricing/recording is identical regardless of
origin; only whether it counts against budget differs, stated explicitly by
each caller. Lives here rather than in cost_budget because cost_budget cannot
import config.model_pricing (which imports app.decorators, which imports
cost_budget back).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
import math
from typing import Annotated, TypedDict, cast

from google.genai.errors import ServerError as GeminiServerError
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
from pydantic import BaseModel, BeforeValidator, ConfigDict

from app.agents.llm.exceptions import LLMStreamStallError
from app.config.model_pricing import TokenCost, calculate_audio_cost, calculate_token_cost
from app.constants.chat import ConversationSource
from app.constants.llm import (
    OPENROUTER_BYOK_KEY,
    OPENROUTER_PROVIDER,
    PROVIDER_NAME_METADATA_KEY,
    UNKNOWN_MODEL_NAME,
    BackgroundCostChannel,
    CostChannel,
)
from app.constants.log_tags import LogTag
from app.db.repositories.llm_calls import llm_calls_repository, split_lane_thread
from app.models.agent_config import AgentConfigurable, StepTurnRef
from app.models.llm_call_models import (
    CostSource,
    ErrorFamily,
    LLMCallDocument,
    ModelCallSpend,
    call_status,
    carries_usage,
)
from app.services.cost_budget import record_model_call_usage
from app.services.llm_usage_analytics import capture_llm_call
from app.utils.background_tasks import spawn_background_task
from app.utils.hot_path import after_reply_shown
from shared.py.wide_events import current_workflow_execution_id, log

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
    LLMStreamStallError,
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


#: ``SourceCategory.BG`` — the category every non-interactive run falls into.
_BACKGROUND_SOURCE_CATEGORY = "bg"


_Count = int | float | str | None


def _mapping_or_none(value: object) -> object:
    """Pass a mapping through; anything else a provider sent in its place reads as absent."""
    return value if isinstance(value, Mapping) else None


class _TokenDetails(BaseModel):
    cache_read: _Count = None
    reasoning: _Count = None


class _UsageMetadata(BaseModel):
    """LangChain's normalised usage_metadata: the counts each metering route prices from."""

    model_config = ConfigDict(extra="ignore")

    input_tokens: _Count = None
    output_tokens: _Count = None
    input_token_details: Annotated[_TokenDetails | None, BeforeValidator(_mapping_or_none)] = None
    output_token_details: Annotated[_TokenDetails | None, BeforeValidator(_mapping_or_none)] = None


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
    incomplete_details: Annotated[_IncompleteDetails | None, BeforeValidator(_mapping_or_none)] = (
        None
    )
    usage_metadata: Annotated[_NativeUsage | None, BeforeValidator(_mapping_or_none)] = None


class _CostDetails(BaseModel):
    upstream_inference_cost: object = None


class _SpendReport(BaseModel):
    """What an OpenRouter usage report states about money."""

    model_config = ConfigDict(extra="ignore")

    cost: object = None
    cost_details: Annotated[_CostDetails | None, BeforeValidator(_mapping_or_none)] = None


class _WideEventAmbient(BaseModel):
    """The accumulated wide event, read only for the enclosing run's worker identity and source."""

    model_config = ConfigDict(extra="ignore", coerce_numbers_to_str=True)

    job_id: str | None = None
    task: str | None = None
    conversation_source: str | None = None


@dataclass(frozen=True)
class _AmbientWorker:
    """Worker/workflow identity of the call in flight; all None outside a boundary."""

    workflow_execution_id: str | None
    job_id: str | None
    task_name: str | None


class TokenUsage(TypedDict):
    """The four token counts every metering route prices a call from."""

    input_tokens: int
    output_tokens: int
    cached_tokens: int
    reasoning_tokens: int


@dataclass(frozen=True)
class LLMCallContext:
    """Everything about a model call that is NOT its price or its token counts.

    One object rather than a dozen keyword arguments, for the same reason
    LLMInvokeOptions exists: the seam already sits at the repo's
    argument-count ceiling. Every field is what the CALL SITE knows and the
    metering seam cannot re-derive — the seam is shared by four routes that see
    very different amounts of context, so each states what it has and leaves the
    rest None instead of the seam guessing.

    Deliberately carries no message content. This object is what becomes an
    llm_calls ledger row, and that table stores counts and
    identifiers only.
    """

    #: The lane label the ``llm_call`` wide event carries, verbatim.
    agent_name: str
    #: Auxiliary work GAIA chose to do, rather than the user's own turn.
    background: bool
    #: Whether this spend counts against the user's allowance (agent-graph work
    #: they asked for) or is auxiliary background COGS (recorded, never charged).
    #: Required, with no default, so every call site states it explicitly.
    charge_to_budget: bool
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


@dataclass(frozen=True)
class _PricedCall:
    """One model call after pricing — the shared input of both internal writes.

    Grouped rather than passed as eight parallel keywords so the rollup write
    and the ledger write cannot be handed different versions of the same call.
    """

    user_id: str | None
    model_name: str
    usage: TokenUsage
    root_request_id: str | None
    total_cost: float
    #: Whether ``total_cost`` came from the provider or from our price table.
    cost_source: CostSource
    #: Why the call failed; None when it succeeded. An error row books no money and no
    #: tokens; it exists so a provider outage reads as a spike in failures rather than
    #: a silent dip in traffic.
    error_family: ErrorFamily | None = None
    #: Seconds of audio an audio model billed; 0 for a token-priced call.
    audio_seconds: float = 0.0


def _ambient_wide_event() -> _WideEventAmbient:
    return _WideEventAmbient.model_validate(log.get())


def _ambient_worker_context() -> _AmbientWorker:
    """Worker/workflow identity for the call in flight, from the wide event.

    job_id/task_name come from arq_task's wide_task boundary,
    workflow_execution_id from the workflow task — the same ContextVar the
    llm_call log line is built from, so the ledger and wide event agree by
    construction. Empty (None) outside a boundary.
    """
    fields = _ambient_wide_event()
    return _AmbientWorker(
        workflow_execution_id=current_workflow_execution_id(),
        job_id=fields.job_id or None,
        task_name=fields.task or None,
    )


def _build_ledger_document(call: _PricedCall, context: LLMCallContext) -> LLMCallDocument:
    """Assemble one ledger row. Pure — no I/O, so it is directly testable."""
    usage: TokenUsage = call.usage
    lane = split_lane_thread(context.thread_id)
    ambient = _ambient_worker_context()
    return LLMCallDocument(
        created_at=datetime.now(UTC),
        user_id=call.user_id,
        agent_name=context.agent_name,
        background=context.background,
        charge_to_budget=context.charge_to_budget,
        model_requested=call.model_name,
        model_served=context.model_served,
        provider=context.provider,
        input_tokens=usage["input_tokens"],
        cached_tokens=usage["cached_tokens"],
        output_tokens=usage["output_tokens"],
        reasoning_tokens=usage["reasoning_tokens"],
        audio_seconds=call.audio_seconds,
        cost_usd=call.total_cost,
        cost_source=call.cost_source,
        error_family=call.error_family,
        generation_id=context.generation_id,
        conversation_id=context.conversation_id or lane.conversation_id,
        lane_thread=lane.lane_thread,
        root_request_id=call.root_request_id,
        workflow_id=context.workflow_id,
        workflow_execution_id=ambient.workflow_execution_id,
        job_id=ambient.job_id,
        task_name=ambient.task_name,
        cause_seq=context.cause_seq,
        channel=context.channel,
        duration_ms=context.duration_ms,
        finish_reason=context.finish_reason,
    )


async def _insert_ledger_row(doc: LLMCallDocument) -> None:
    """Append one row to the llm_calls ledger and mirror the stored row to PostHog, or warn and move on.

    The one place allowed to degrade silently: money is already booked by
    record_model_call_usage and the call is already in the llm_call wide
    event, so a database blip costs only an analytics row (and its event, since
    PostHog mirrors the ledger). Logged as a warning so a gap is measurable.
    """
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


async def record_llm_call(
    *,
    user_id: str | None,
    model_name: str,
    usage: TokenUsage,
    root_request_id: str | None = None,
    provider_cost: float | None = None,
    context: LLMCallContext,
) -> float:
    """Price one model call and record its spend + tokens. Returns the USD cost.

    cached_tokens is billed at the discounted rate (not free); reasoning_tokens
    is already billed as output. A call that reported no tokens and no cost is
    recorded as a no_usage error, never as a free success. Fail-open: a
    pricing/write failure records 0.0 without failing an already-succeeded call.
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
        log.error(
            f"{LogTag.AGENT} model call reported no token usage and no cost — "
            "its spend is unknown and recorded as a no_usage error",
            agent_name=context.agent_name,
            model=model_name,
            model_served=context.model_served,
        )
        _record_error_row(user_id, model_name, "no_usage", context)
        return 0.0
    if reported_cost is not None:
        return await _record(
            _PricedCall(
                user_id=user_id,
                model_name=model_name,
                usage=usage,
                root_request_id=root_request_id,
                total_cost=reported_cost,
                cost_source="provider",
            ),
            context,
        )

    try:
        cost: TokenCost = calculate_token_cost(
            model_name=model_name,
            input_tokens=usage["input_tokens"],
            output_tokens=usage["output_tokens"],
            cached_tokens=usage["cached_tokens"],
        )
        total_cost = float(cost["total_cost"])
    except Exception as e:
        # A pricing failure is an unexpected bug, not an infra blip — surfaced via
        # log.error. Returns 0.0 rather than raising since the call already
        # completed/charged; the dropped spend stays greppable so the under-count is visible.
        log.error(
            f"{LogTag.AGENT} Token cost calc failed — spend recorded as $0 "
            "(budget will under-count this call)",
            model=model_name,
            error=str(e),
            error_type=type(e).__name__,
        )
        total_cost = 0.0

    return await _record(
        _PricedCall(
            user_id=user_id,
            model_name=model_name,
            usage=usage,
            root_request_id=root_request_id,
            total_cost=total_cost,
            cost_source="table",
        ),
        context,
    )


async def record_audio_call(
    *,
    user_id: str | None,
    model_name: str,
    seconds: float,
    context: LLMCallContext,
) -> float:
    """Price one audio-model call by the seconds it billed and record it like a model call.

    A reply that billed no seconds is recorded as a no_usage error, never as a free success.
    """
    if seconds <= 0:
        log.error(
            f"{LogTag.AGENT} audio call reported no billed seconds — "
            "its spend is unknown and recorded as a no_usage error",
            agent_name=context.agent_name,
            model=model_name,
        )
        _record_error_row(user_id, model_name, "no_usage", context)
        return 0.0
    return await _record(
        _PricedCall(
            user_id=user_id,
            model_name=model_name,
            usage=TokenUsage(input_tokens=0, output_tokens=0, cached_tokens=0, reasoning_tokens=0),
            root_request_id=None,
            total_cost=calculate_audio_cost(model_name, seconds),
            cost_source="table",
            audio_seconds=seconds,
        ),
        context,
    )


async def record_failed_llm_call(
    *,
    user_id: str | None,
    model_name: str,
    error: BaseException,
    context: LLMCallContext,
) -> None:
    """Record one provider call that never answered.

    Called after the retry/fallback policy is spent, so this is one row per
    failed call, not per attempt. Books no money and no tokens — none were
    reported on a failed call, and inventing a number would pollute real
    spend; budget windows are not touched, only the ledger.
    """
    _record_error_row(
        user_id, model_name, classify_error_family(error), context, error_type=type(error).__name__
    )


def _record_error_row(
    user_id: str | None,
    model_name: str,
    family: ErrorFamily,
    context: LLMCallContext,
    *,
    error_type: str | None = None,
) -> None:
    """Log and ledger one call that booked nothing: no money, no tokens, budget untouched."""
    failed = _PricedCall(
        user_id=user_id,
        model_name=model_name,
        # Zeroes so a failure sums alongside the successes without inflating anything.
        usage=TokenUsage(input_tokens=0, output_tokens=0, cached_tokens=0, reasoning_tokens=0),
        root_request_id=None,
        total_cost=0.0,
        # Nothing was priced; "table" is the honest source: no provider figure was reported.
        cost_source="table",
        error_family=family,
    )
    _emit_llm_call(failed, context, error_type=error_type)
    spawn_background_task(
        _insert_ledger_row(_build_ledger_document(failed, context)),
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
        agent_name=context.agent_name,
        background=context.background,
        model=call.model_name,
        user_id=call.user_id,
        conversation_id=context.conversation_id,
        thread_id=context.thread_id,
        channel=context.channel,
        generation_id=context.generation_id,
        finish_reason=context.finish_reason,
        duration_ms=context.duration_ms,
        step_index=context.step_index,
        input_tokens=usage["input_tokens"],
        cached_tokens=usage["cached_tokens"],
        output_tokens=usage["output_tokens"],
        reasoning_tokens=usage["reasoning_tokens"],
        cost_usd=call.total_cost,
        cost_source=call.cost_source,
    )


async def _record(call: _PricedCall, context: LLMCallContext) -> float:
    """Write one already-priced call to the budget windows, rollup and ledger.

    Ledger insert is spawned, not awaited — nothing downstream depends on it,
    and awaiting would pay chat latency for an analytics write. Fields are
    captured before the spawn, so the row snapshots this call, not whatever
    context the task runs in.
    """
    _emit_llm_call(call, context)
    spawn_background_task(
        _insert_ledger_row(_build_ledger_document(call, context)),
        name="llm_calls_ledger_insert",
    )

    usage: TokenUsage = call.usage
    try:
        await record_model_call_usage(
            call.user_id,
            ModelCallSpend(
                cost=call.total_cost,
                input_tokens=usage["input_tokens"],
                output_tokens=usage["output_tokens"],
                cached_tokens=usage["cached_tokens"],
                reasoning_tokens=usage["reasoning_tokens"],
            ),
            call.root_request_id,
            charge_to_budget=context.charge_to_budget,
        )
    except Exception as e:
        # Fail-open: a Redis blip must never fail an already-completed call.
        # record_model_call_usage already fails open per-op; this is the outer backstop.
        log.warning(
            f"{LogTag.AGENT} Cost/token budget recording failed (failing open)",
            error=str(e),
            error_type=type(e).__name__,
        )

    return call.total_cost


def _first_present(preferred: _Count, fallback: _Count) -> _Count:
    return fallback if preferred is None else preferred


def extract_message_usage(message: AIMessage) -> TokenUsage:
    """Return input/output/cached/reasoning token counts from a message's usage metadata.

    Reads message.usage_metadata, falling back to response_metadata.usage_metadata
    for providers that only populate that. cached_tokens comes from
    input_token_details.cache_read or cached_content_token_count;
    reasoning_tokens from output_token_details.reasoning. Missing fields default to 0.
    """
    usage = _UsageMetadata.model_validate(message.usage_metadata or {})
    resp_usage = _ResponseMetadata.model_validate(message.response_metadata or {}).usage_metadata
    native = resp_usage or _NativeUsage()

    input_tokens = int(usage.input_tokens or 0)
    output_tokens = int(usage.output_tokens or 0)
    cached_tokens = int((usage.input_token_details or _TokenDetails()).cache_read or 0)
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


def resolve_cause_seq(configurable: AgentConfigurable) -> int | None:
    """Return the conversation log seq the run's chat step answers; None for a run outside a chat step."""
    step: StepTurnRef | None = configurable.get("conversation_step")
    return None if step is None else int(step["cause_through"])


def resolve_channel(
    configurable: AgentConfigurable, *, background: bool = False
) -> CostChannel | None:
    """Which surface originated this call, from the run's own configurable.

    conversation_source comes from the entry point, inherited by every child agent. A run
    with none books to a BackgroundCostChannel: WORKFLOW, TODO (a tracked todo's run), or
    SYSTEM when marked background. KNOWN GAP: voice reports "web".
    """
    source = configurable.get("conversation_source")
    if source:
        return ConversationSource(source)
    # Enclosing run's boundary, for calls with a bare config (an auxiliary
    # one-shot inside an executor run) — without it a user's web turn records
    # as "system", undercounting exactly where executor COGS-by-channel matters.
    ambient = _ambient_wide_event().conversation_source
    if ambient:
        return ConversationSource(ambient)
    if configurable.get("workflow_id"):
        return BackgroundCostChannel.WORKFLOW
    if configurable.get("active_todo_id"):
        return BackgroundCostChannel.TODO
    if background or configurable.get("source_category") == _BACKGROUND_SOURCE_CATEGORY:
        return BackgroundCostChannel.SYSTEM
    return None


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


def classify_error_family(error: BaseException) -> ErrorFamily:
    """Bucket a failed provider call by exception TYPE, never by message text.

    Provider messages embed ids/prompt fragments that change without notice,
    so type gives the handful of actionable buckets. Order matters:
    rate-limit and timeout types are also members of broader unavailability sets.
    """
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
