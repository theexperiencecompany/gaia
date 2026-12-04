"""Transport for the JEV Decisions API, shared by every question asked of it (HIL, trigger gates).

One POST per call, validated where received. Failure raises — each caller
decides its own degradation (LLM fallback, ask, leave pending), never this
module.
"""

from collections.abc import Mapping

import httpx

from app.constants.hil import (
    HIL_JEV_ERROR_BODY_CHARS,
    HIL_JEV_MODEL_NAME,
    HIL_JEV_TIMEOUT_SECONDS,
    HIL_JEV_URL,
)
from app.constants.providers import CredentialProviderName
from app.models.jev_models import JevDecisionsResponse
from app.services.providers.provider_credentials_service import ProviderConfig, resolve


class JevUnconfiguredError(RuntimeError):
    """No OpenRouter key is saved or set, so JEV cannot be asked at all (a self-host without one)."""


class JevRequestError(RuntimeError):
    """The Decisions API refused the call; the message carries the status and the provider's reason."""


async def post_decisions(
    state: Mapping[str, object], questions: Mapping[str, Mapping[str, object]]
) -> JevDecisionsResponse:
    """One Decisions call on the saved or env OpenRouter key; raises on a missing key, transport failure, or a malformed body."""
    config: ProviderConfig | None = await resolve(CredentialProviderName.OPENROUTER)
    key = config.api_key if config else None
    if not key:
        raise JevUnconfiguredError("No OpenRouter key saved or set; cannot reach the JEV judge")
    async with httpx.AsyncClient(timeout=HIL_JEV_TIMEOUT_SECONDS) as client:
        resp = await client.post(
            HIL_JEV_URL,
            json={"model": HIL_JEV_MODEL_NAME, "state": state, "questions": questions},
            headers={"Authorization": f"Bearer {key}"},
        )
        try:
            resp.raise_for_status()
        except httpx.HTTPStatusError as e:
            # httpx's own message omits the body, which is where the provider says why (402 credits, 400 schema).
            raise JevRequestError(
                f"Decisions API returned {resp.status_code}: {resp.text[:HIL_JEV_ERROR_BODY_CHARS]}"
            ) from e
        return JevDecisionsResponse.model_validate(resp.json())
