"""Live-connectivity probe for a chat provider credential, before anything trusts it.

The setup API's test route and the CLI's first-boot save (app/scripts/save_provider.py)
both call probe_provider, so gaia up refuses exactly the keys the wizard refuses.
Details never carry credentials: provider error messages are redacted, URLs carry no query.
"""

from dataclasses import dataclass, field
import re
from typing import TypedDict, cast

import httpx
from pydantic import BaseModel, ValidationError

from app.constants.llm import (
    OPENAI_API_URL,
    OPENROUTER_API_URL,
    UNKNOWN_MODEL_NAME,
    LLMProviderName,
)
from app.constants.llm_ledger import PROVIDER_PROBE_LABEL
from app.constants.providers import (
    LLM_MODEL_PROFILES,
    CredentialProviderName,
    ProviderTestFailure,
)
from app.services.llm_attribution import CallSubject
from app.services.llm_metering import TokenUsage, recorded_call
from app.services.providers.provider_credentials_service import (
    ProviderConfig,
    cloudflare_api_url,
    missing_fields,
)
from app.services.providers.provider_registry import PROVIDER_SPECS, ConfigField
from app.services.providers.provider_setup_service import assert_provider_endpoint_safe

_GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"
_CANONICAL_API_URLS: dict[CredentialProviderName, str] = {
    CredentialProviderName.OPENROUTER: OPENROUTER_API_URL,
    CredentialProviderName.OPENAI: OPENAI_API_URL,
}
_PROBE_TIMEOUT_SECONDS = 10.0
# OpenAI refuses a cap of 1 (400 "max_tokens ... reached"); reasoning models answer 200 at 16.
_PROBE_MAX_COMPLETION_TOKENS = 16
_PROBE_PROMPT = "Reply with OK."
_AUTH_REJECTED_STATUSES = frozenset({401, 403})
_RATE_LIMITED_STATUS = 429
# OpenAI echoes a rejected key back in its error message.
_API_KEY_RE = re.compile(r"\bsk-[\w*.-]+")


@dataclass(frozen=True)
class ProbeResult:
    """One probe's outcome; the detail never carries credentials."""

    ok: bool
    detail: str
    failure: ProviderTestFailure | None = None
    models: list[str] = field(default_factory=list)


def _field_label(provider: CredentialProviderName, field: ConfigField) -> str:
    """Return what the provider's card calls one config field."""
    preset = PROVIDER_SPECS[provider].preset
    labels: dict[ConfigField, str | None] = {
        "api_key": preset.api_key_label,
        "account_id": preset.account_id_label,
        "api_secret": preset.second_key_label,
        "base_url": "base URL",
        "model": "model",
    }
    return labels[field] or field


def _http_failure(status_code: int) -> ProviderTestFailure:
    if status_code in _AUTH_REJECTED_STATUSES:
        return ProviderTestFailure.AUTH_REJECTED
    if status_code == _RATE_LIMITED_STATUS:
        return ProviderTestFailure.RATE_LIMITED
    return ProviderTestFailure.REFUSED


class _WireErrorDetail(TypedDict, total=False):
    """The object form of an OpenAI-wire error: {"error": {"message": ...}}."""

    message: str


class _WireError(TypedDict, total=False):
    """An OpenAI-wire error body; the error is an object, or a bare string on a scope failure."""

    error: _WireErrorDetail | str


class _GeminiModel(TypedDict, total=False):
    """One entry of a name-keyed model list, e.g. {"name": "models/gemini-..."}."""

    name: str


class _NamedModelList(TypedDict, total=False):
    """The {"models": [{"name": ...}]} envelope Gemini's listModels and Ollama's /api/tags return."""

    models: list[_GeminiModel]


class _WireUsage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0


class _WireReply(BaseModel):
    """The part of an OpenAI-wire completion that says what it used."""

    usage: _WireUsage | None = None


def _reported_usage(response: httpx.Response) -> TokenUsage | None:
    """Return what the probe's completion used; None from an endpoint whose body does not say."""
    try:
        usage = _WireReply.model_validate_json(response.content).usage
    except ValidationError:
        return None
    if usage is None:
        return None
    return TokenUsage(
        input_tokens=usage.prompt_tokens,
        output_tokens=usage.completion_tokens,
        cached_tokens=0,
        reasoning_tokens=0,
    )


async def probe_provider(provider: CredentialProviderName, config: ProviderConfig) -> ProbeResult:
    """Probe one provider endpoint; its listed models come back sorted.

    A config missing a field the provider's spec requires fails as not configured
    before any request. A base-url provider whose endpoint fails the SSRF guard
    raises a 422 instead of a soft failure; ollama may be private.
    """
    await assert_provider_endpoint_safe(provider, config.base_url)
    if missing := missing_fields(provider, config):
        fields = " and ".join(_field_label(provider, field) for field in missing)
        return ProbeResult(
            ok=False,
            detail=f"No {fields} configured for {PROVIDER_SPECS[provider].preset.label}",
            failure=ProviderTestFailure.NOT_CONFIGURED,
        )
    try:
        async with httpx.AsyncClient(timeout=_PROBE_TIMEOUT_SECONDS) as client:
            if provider == CredentialProviderName.GEMINI:
                return await _probe_gemini(client, str(config.api_key))
            if provider == CredentialProviderName.OLLAMA:
                return await _probe_ollama(client, str(config.base_url))
            return await _probe_openai_wire(provider, client, config)
    except httpx.HTTPError as e:
        failure = (
            ProviderTestFailure.TIMEOUT
            if isinstance(e, httpx.TimeoutException)
            else ProviderTestFailure.UNREACHABLE
        )
        return ProbeResult(
            ok=False, detail=f"Could not reach {provider}: {type(e).__name__}", failure=failure
        )


def _openai_wire_api_url(provider: CredentialProviderName, config: ProviderConfig) -> str:
    """Return the API root an OpenAI-wire lane dials: canonical, derived from the account, or configured."""
    if canonical_url := _CANONICAL_API_URLS.get(provider):
        return canonical_url
    if provider == CredentialProviderName.CLOUDFLARE:
        return cloudflare_api_url(config)
    return str(config.base_url).rstrip("/")


async def _probe_openai_wire(
    provider: CredentialProviderName, client: httpx.AsyncClient, config: ProviderConfig
) -> ProbeResult:
    """Run the one call GAIA makes on this lane: a tiny chat completion on its model.

    Listing models is not it: a restricted OpenAI key lacks api.model.read yet chats fine.
    """
    label = PROVIDER_SPECS[provider].preset.label
    api_key = config.api_key
    model = config.model or LLM_MODEL_PROFILES[LLMProviderName(provider)].chat
    try:
        async with recorded_call(
            model or UNKNOWN_MODEL_NAME, CallSubject(PROVIDER_PROBE_LABEL)
        ) as answer:
            response = await client.post(
                f"{_openai_wire_api_url(provider, config)}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": _PROBE_PROMPT}],
                    "max_completion_tokens": _PROBE_MAX_COMPLETION_TOKENS,
                },
            )
            response.raise_for_status()
            answer.usage = _reported_usage(response)
    except httpx.HTTPStatusError as e:
        refused = e.response
    else:
        return ProbeResult(ok=True, detail=f"Connected to {label}")
    reason = _wire_error_reason(refused, api_key)
    failure = _http_failure(refused.status_code)
    if failure is ProviderTestFailure.AUTH_REJECTED:
        return ProbeResult(ok=False, detail=f"{label} rejected the key: {reason}", failure=failure)
    return ProbeResult(
        ok=False, detail=f"{label} refused the test request: {reason}", failure=failure
    )


def _wire_error_reason(response: httpx.Response, api_key: str | None) -> str:
    """Return the provider's own error message with any key redacted, else the HTTP status."""
    fallback = f"HTTP {response.status_code}"
    try:
        body = response.json()
    except ValueError:
        return fallback
    if not isinstance(body, dict):
        return fallback
    payload: _WireError = cast(_WireError, body)
    error = payload.get("error")
    if isinstance(error, dict):
        detail: _WireErrorDetail = error
        message = detail.get("message")
    else:
        message = error
    if not isinstance(message, str) or not message:
        return fallback
    if api_key:
        message = message.replace(api_key, "[redacted]")
    return _API_KEY_RE.sub("[redacted]", message)


async def _probe_gemini(client: httpx.AsyncClient, api_key: str) -> ProbeResult:
    response = await client.get(_GEMINI_MODELS_URL, params={"key": api_key})
    if response.status_code != 200:
        return ProbeResult(
            ok=False,
            detail=f"Gemini returned HTTP {response.status_code}",
            failure=_http_failure(response.status_code),
        )
    payload: _NamedModelList = cast(_NamedModelList, response.json())
    listed: list[_GeminiModel] = payload.get("models", [])
    names = (str(m["name"]).removeprefix("models/") for m in listed if m.get("name"))
    return ProbeResult(ok=True, detail="Connected to Google Gemini", models=sorted(names))


async def _probe_ollama(client: httpx.AsyncClient, base_url: str) -> ProbeResult:
    response = await client.get(f"{base_url.rstrip('/')}/api/tags")
    if response.status_code != 200:
        return ProbeResult(
            ok=False,
            detail=f"Ollama returned HTTP {response.status_code}",
            failure=_http_failure(response.status_code),
        )
    payload: _NamedModelList = cast(_NamedModelList, response.json())
    listed: list[_GeminiModel] = payload.get("models", [])
    models = sorted(str(m["name"]) for m in listed if m.get("name"))
    return ProbeResult(ok=True, detail="Connected to Ollama", models=models)
