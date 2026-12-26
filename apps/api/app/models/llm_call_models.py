"""The llm_calls ledger's document: one priced model call, counts and identifiers only.

Any COGS/spend query must filter on charge_to_budget: True is spend metered against the user's
allowance, False is background work done on their behalf (counted for COGS, never charged).
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, computed_field, model_validator

from app.constants.llm import CostChannel
from app.constants.llm_ledger import CacheBreak, LlmJob, LlmStep
from app.models.document_models import StoredDocument
from app.models.field_types import FiniteFloat, Int32, UsdCost

#: Where cost_usd came from. "estimated": the counts themselves are ours, not the provider's.
#: "unpriced": nobody has a price for it, so cost_usd is 0 and the real cost is unknown.
CostSource = Literal["provider", "table", "estimated", "unpriced"]
CallStatus = Literal["ok", "error"]
#: Why a call failed, from the exception type. "no_usage": it answered and reported neither tokens
#: nor a cost. "cancelled": the caller gave up on it (a Stop, a deadline, a stall), so the provider
#: may still have billed what it had done.
ErrorFamily = Literal[
    "rate_limit",
    "timeout",
    "provider_unavailable",
    "invalid_request",
    "no_usage",
    "cancelled",
    "other",
]


def call_status(error_family: ErrorFamily | None) -> CallStatus:
    """Return how a call ended: an error exactly when it failed with an error family."""
    return "ok" if error_family is None else "error"


def carries_usage(input_tokens: int, output_tokens: int, cost_usd: float | None) -> bool:
    """Whether a call reported anything it could be priced from."""
    return bool(input_tokens or output_tokens or cost_usd)


class LLMCallDocument(StoredDocument):
    """One priced model call, as it lands in the ledger.

    Every field is a count, a flag, a timestamp or an identifier. Adding a field
    that carries prompt or completion text — even a truncated preview — breaks
    the ledger's one invariant.
    """

    created_at: datetime

    # --- what it was for (None only on rows older than the labels) ---
    job: LlmJob | None = None
    step: LlmStep | None = None

    # --- who and which lane ---
    #: Absent on system lanes that run without a user (and on any path where the
    #: user id never reached the metering seam) — a real "nobody", not a default.
    user_id: str | None = None
    #: The lane label the ``llm_call`` wide event carries, verbatim.
    agent_name: str
    #: Auxiliary/background work GAIA chose to do, rather than the user's turn.
    background: bool
    #: Whether this spend counted against the user's daily allowance — see the
    #: module docstring: charged and uncharged rows answer different questions
    #: and must not be summed together.
    charge_to_budget: bool

    # --- what served it ---
    #: The model we asked for (the lane's configured id).
    model_requested: str
    #: The model the provider says answered. ``None`` when the response carried
    #: no model name.
    model_served: str | None = None
    #: The UPSTREAM that served the call, when named. Almost always ``None``:
    #: ChatOpenRouter drops OpenRouter's ``provider`` field, so
    #: ``generation_id`` is the handle that resolves it instead. Never guessed.
    provider: str | None = None

    # --- what it cost ---
    input_tokens: Int32 = 0
    #: The part of input_tokens read from the provider's prompt cache.
    cached_tokens: Int32 = 0
    #: The part of input_tokens written to it, billed above the plain input rate on OpenAI.
    cache_write_tokens: Int32 = 0
    output_tokens: Int32 = 0
    reasoning_tokens: Int32 = 0
    #: Seconds of audio an audio model billed; 0 for every token-priced call.
    audio_seconds: FiniteFloat = 0.0
    cost_usd: UsdCost = 0.0
    #: Who says what the call cost: the provider, our price table, an estimate, or nobody.
    cost_source: CostSource
    #: OpenRouter's generation id — the spot-audit handle back to the upstream.
    generation_id: str | None = None
    #: Why the provider stopped generating ("stop", "length", "tool_calls",
    #: "content_filter", …). A run of ``length`` across one lane is a truncation
    #: bug that otherwise only shows up as users reporting cut-off answers.
    finish_reason: str | None = None

    # --- what the input was made of; None where the call has no such parts ---
    #: Our split of input_tokens, measured on the request's text and scaled to the provider's count.
    #: The rest of input_tokens is history: turns an earlier call of the thread already sent.
    tool_schema_tokens: Int32 | None = None
    #: The system messages that open the request.
    static_prompt_tokens: Int32 | None = None
    #: Everything after the model's last turn: the new message, or the tool results it waits on.
    new_content_tokens: Int32 | None = None
    #: Why an agent step could not reuse its prompt; None when it did, and on every other step.
    cache_break: CacheBreak | None = None

    # --- how it ended ---
    #: Why the call failed after retries were exhausted; None for a call that succeeded.
    #: Error rows are kept so an outage shows as a spike in failures, not a quiet drop in traffic.
    error_family: ErrorFamily | None = None

    # --- where it ran ---
    #: The TRUE conversation uuid, bare (see :func:`split_lane_thread`).
    conversation_id: str | None = None
    #: The wrapped checkpoint thread when the call ran on a child lane.
    lane_thread: str | None = None
    #: The message, to-do wake or fire the call was spent on, through the reply that delivers its
    #: work (services/conversation/request_booking.py); a run's own id where nothing logged asked
    #: for it, and None for work bounded by no run.
    root_request_id: str | None = None
    workflow_id: str | None = None
    workflow_execution_id: str | None = None
    #: ARQ job identity, for calls made inside a worker task.
    job_id: str | None = None
    task_name: str | None = None
    #: The conversation log seq whose inputs this call answers (the chat step's
    #: ``cause_through``); ``None`` outside a chat step.
    cause_seq: Int32 | None = None
    #: The originating surface ("web", "discord", "telegram", "whatsapp", "slack",
    #: "voice"), or a BackgroundCostChannel for a run no surface started; threaded
    #: from the request, never inferred from agent name (comms serves every surface).
    channel: CostChannel | None = None

    # --- how long it took ---
    #: Wall time of the provider call. ``None`` where the seam cannot measure it
    #: (a message metered after the fact, not around its own invocation).
    duration_ms: Int32 | None = None

    #: Identity of the log event a backfilled row was rebuilt from, so ``--apply`` re-runs as a
    #: no-op; present only on rebuilt rows, so analysis can exclude them.
    backfill_key: str | None = None

    @computed_field
    @property
    def status(self) -> CallStatus:
        """How the call ended: an error exactly when it carries an error family."""
        return call_status(self.error_family)

    @model_validator(mode="after")
    def _a_success_carries_usage(self) -> "LLMCallDocument":
        """Refuse an ok row with no tokens and no cost: it would book a lost cost as a free call.

        An unpriced row already says its cost is unknown.
        """
        if (
            self.status == "ok"
            and self.cost_source != "unpriced"
            and not carries_usage(self.input_tokens, self.output_tokens, self.cost_usd)
        ):
            raise ValueError("an ok llm_calls row carries no tokens and no cost")
        return self


class LLMCallUpdate(BaseModel):
    """No field is settable: a recorded call is a historical fact.

    Only a price found to be wrong is corrected, in place, by a backfill (Repricing).
    """

    model_config = ConfigDict(extra="forbid")


class Repricing(BaseModel):
    """What one stored call cost after all, priced from our table."""

    model_config = ConfigDict(extra="forbid")

    id: str
    cost_usd: UsdCost
    cache_write_tokens: Int32


class ModelCallSpend(BaseModel):
    """One model call's cost and token counts, as the Redis budget counters take them."""

    model_config = ConfigDict(extra="forbid")

    cost: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0
