"""Transport for the JEV Decisions API, shared by every question asked of it (HIL, trigger gates).

One POST per call, validated where received and recorded in the ledger, never charged to
the user. Failure raises — each caller decides its own degradation (LLM fallback, ask,
leave pending), never this module.
"""

from collections.abc import Mapping
import time
from urllib.parse import urljoin

import httpx
from pydantic import BaseModel, ConfigDict

from app.constants.hil import (
    HIL_JEV_MODEL_NAME,
    HIL_JEV_TIMEOUT_SECONDS,
    JevFailure,
)
from app.constants.llm import OPENROUTER_API_URL
from app.constants.providers import CredentialProviderName
from app.models.jev_models import JevDecisionsResponse
from app.services.llm_attribution import CallSubject
from app.services.llm_metering import CallOwner, TokenUsage, recorded_call, reported_spend
from app.services.providers.provider_credentials_service import ProviderConfig, resolve


def decisions_url(base_url: str | None) -> str:
    """Return OpenRouter's Decisions route, which sits beside v1 under /api.

    A configured OpenRouter base (a test stack's model server) moves it with the
    model calls; production refuses to boot with that override set.
    """
    # A base given with its trailing slash resolves the same: "v1//" + "../" still lands on /api.
    return urljoin(f"{base_url or OPENROUTER_API_URL}/", "../alpha/decisions")


class JevUnconfiguredError(RuntimeError):
    """No OpenRouter key is saved or set, so JEV cannot be asked at all (a self-host without one)."""


class JevPaymentRequiredError(RuntimeError):
    """OpenRouter returned HTTP 402; circuit-broken briefly so turns do not hammer an exhausted key."""


_PAYMENT_BREAKER_SECONDS = 300.0
_payment_blocked_until: dict[tuple[str, str | None], float] = {}


# First match wins; anything else is an error, so it is alerted on.
_FAILURES: tuple[tuple[type[Exception] | tuple[type[Exception], ...], JevFailure], ...] = (
    (JevUnconfiguredError, JevFailure.UNCONFIGURED),
    ((TimeoutError, httpx.TimeoutException), JevFailure.TIMEOUT),
    # Pydantic's ValidationError and a body that is not JSON are both ValueErrors.
    (ValueError, JevFailure.MALFORMED),
)


# Built at import, so a caller's deadline never pays first-use setup (lazy transport imports,
# the CA bundle load) synchronously on the event loop; it also keeps the TLS connection pooled.
jev_http_client = httpx.AsyncClient(timeout=HIL_JEV_TIMEOUT_SECONDS)


def jev_failure(error: Exception) -> JevFailure:
    """Name why a JEV call, or the read of its answer, gave nothing usable; anything unforeseen is ERROR."""
    return next(
        (failure for kinds, failure in _FAILURES if isinstance(error, kinds)), JevFailure.ERROR
    )


class _BilledUsage(BaseModel):
    """A decision's usage; OpenRouter's price keys ride along for reported_spend."""

    model_config = ConfigDict(extra="allow")

    input_tokens: int | None = None
    output_tokens: int | None = None


class _Billing(BaseModel):
    """The part of a Decisions body that says what it cost and who served it."""

    model_config = ConfigDict(extra="ignore")

    id: str | None = None
    model: str | None = None
    provider: str | None = None
    usage: _BilledUsage = _BilledUsage()


async def post_decisions(
    state: Mapping[str, object],
    questions: Mapping[str, Mapping[str, object]],
    *,
    label: str | None = None,
    user_id: str | None = None,
    model: str = HIL_JEV_MODEL_NAME,
) -> JevDecisionsResponse:
    """One Decisions call on the saved or env OpenRouter key; raises on a missing key, transport failure, or a malformed body.

    label names the decision in the ledger, where one without it is unattributed; user_id is
    whose it is, where no run says.
    """
    config: ProviderConfig | None = await resolve(CredentialProviderName.OPENROUTER)
    if config is None or not config.api_key:
        raise JevUnconfiguredError("No OpenRouter key saved or set; cannot reach the JEV judge")
    breaker_key = (config.api_key, config.base_url)
    if time.monotonic() < _payment_blocked_until.get(breaker_key, 0.0):
        raise JevPaymentRequiredError("OpenRouter JEV circuit-broken after HTTP 402")
    async with recorded_call(
        model,
        CallSubject(label) if label else None,
        owner=CallOwner(user_id=user_id),
    ) as answer:
        resp = await jev_http_client.post(
            decisions_url(config.base_url),
            json={"model": model, "state": state, "questions": questions},
            headers={"Authorization": f"Bearer {config.api_key}"},
        )
        if resp.status_code == 402:
            _payment_blocked_until[breaker_key] = time.monotonic() + _PAYMENT_BREAKER_SECONDS
            raise JevPaymentRequiredError("OpenRouter returned HTTP 402 for JEV decisions")
        resp.raise_for_status()
        body: object = resp.json()
        # Read ahead of the answers: a decision we cannot use was still paid for.
        billed = _Billing.model_validate(body)
        answer.usage = TokenUsage(
            input_tokens=billed.usage.input_tokens or 0,
            output_tokens=billed.usage.output_tokens or 0,
            cached_tokens=0,
            reasoning_tokens=0,
        )
        answer.cost = reported_spend(billed.usage.model_dump())
        answer.model_served = billed.model
        answer.provider = billed.provider
        answer.generation_id = billed.id
        return JevDecisionsResponse.model_validate(body)
