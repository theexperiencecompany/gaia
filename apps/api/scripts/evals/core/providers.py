"""Provider catalog: config loading, health checks, rotation, settings pinning."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import tomllib

import httpx

from .types import PriceBook, ProviderHealth, ProviderPrice
from .wire_meter import WirePrice

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.toml"

_DEFAULT_LANE = "custom"


@dataclass
class ProviderConfig:
    """A configured provider lane with its env-backed credentials and budget."""

    name: str
    lane: str
    base_url: str | None
    api_key: str | None
    model: str
    budget_usd: float
    price_in_per_1m: float
    price_out_per_1m: float
    discount_pct: float = 0.0

    def configured(self) -> bool:
        return bool(self.api_key)


@dataclass
class EvalConfig:
    providers: dict[str, ProviderConfig]
    rotation_order: list[str]
    default_max_usd: float
    judge: dict[str, str]
    wire_prices: dict[str, WirePrice] = field(default_factory=dict)


def _env_or_empty(*names: str) -> str:
    for name in names:
        value = os.environ.get(name, "")
        if value:
            return value
    return ""


def _load_app_env() -> None:
    """Seed process env from apps/api/.env (provider keys live there)."""
    env_path = Path(__file__).resolve().parents[3] / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def load_config(path: Path = CONFIG_PATH) -> EvalConfig:
    _load_app_env()
    with path.open("rb") as f:
        raw = tomllib.load(f)

    providers: dict[str, ProviderConfig] = {}
    for name, p in raw["providers"].items():
        # No DEV_LLM_BASE_URL fallback: a lane that declares no base URL is a
        # native one (openrouter, gemini), and handing it the custom development
        # endpoint pointed its health probe — and any rotation retry — at the
        # very backend it exists to be an alternative to.
        base = _env_or_empty(p.get("base_url_env", ""))
        key = _env_or_empty(p.get("api_key_env", ""))
        model_env = p.get("model_env", "")
        model = p.get("model") or _env_or_empty(model_env)
        if not model and not model_env:
            # Only a lane that declares NO model env gets the default model. A
            # declared-but-unresolved model_env must not be silently replaced —
            # the substitution once pointed the gemini lane at a model id it
            # does not serve, and rotation retried the wrong backend with the
            # wrong model instead of saying so.
            model = "deepseek-v4-flash"
        providers[name] = ProviderConfig(
            name=name,
            lane=p.get("lane", _DEFAULT_LANE),
            base_url=base or None,
            api_key=key or None,
            model=model,
            budget_usd=float(p.get("budget_usd", 0.0)),
            price_in_per_1m=float(p.get("price_in_per_1m", 0.0)),
            price_out_per_1m=float(p.get("price_out_per_1m", 0.0)),
            discount_pct=float(p.get("discount_pct", 0.0)),
        )

    return EvalConfig(
        providers=providers,
        rotation_order=list(raw["rotation"]["order"]),
        default_max_usd=float(raw["cost"].get("default_max_usd", 8.0)),
        judge=dict(raw["judge"]),
        wire_prices={
            model: WirePrice(**price) for model, price in raw.get("wire_prices", {}).items()
        },
    )


def price_book(cfg: EvalConfig) -> PriceBook:
    """Per-provider pricing, built once from the catalog."""
    return {
        name: ProviderPrice(p.price_in_per_1m, p.price_out_per_1m, p.discount_pct)
        for name, p in cfg.providers.items()
    }


def judge_model(cfg: EvalConfig) -> str:
    """Resolve the judge model id from the configured env var."""
    return _env_or_empty(cfg.judge.get("model_env", "")) or "deepseek-v4-pro"


def health_check(p: ProviderConfig) -> ProviderHealth:
    """Cheap 1-token probe; skips (with reason) when credentials are missing.

    The key check comes first for every lane. A lane exempt from the probe used
    to be exempt from the key check too, so gemini reported healthy with no
    GOOGLE_API_KEY at all: the run added it to the rotation and then failed
    at transport time on every single case, one authentication error at a time.
    """
    if not p.configured():
        return ProviderHealth(False, f"no API key for provider '{p.name}' (env missing)")
    if not p.model:
        return ProviderHealth(
            False, f"provider '{p.name}' declares a model_env that is not set in the environment"
        )
    if p.lane != _DEFAULT_LANE:
        # Only the custom lane exposes an OpenAI-compatible base URL we can
        # probe. A native lane is served through the app's own client, so the
        # key is the only thing checkable from here.
        return ProviderHealth(True, f"{p.lane} lane verified by key presence only")
    if not p.base_url:
        return ProviderHealth(False, f"provider '{p.name}' has no base URL")
    return _probe_chat_completions(p, p.base_url)


def _probe_chat_completions(p: ProviderConfig, base_url: str) -> ProviderHealth:
    """Send a 1-token chat completion to an OpenAI-compatible endpoint."""
    url = base_url.rstrip("/") + "/chat/completions"
    try:
        r = httpx.post(
            url,
            headers={"Authorization": f"Bearer {p.api_key}"},
            json={
                "model": p.model,
                "messages": [{"role": "user", "content": "hi"}],
                "max_tokens": 1,
            },
            timeout=15.0,
        )
    except httpx.HTTPError as e:
        return ProviderHealth(False, f"{p.name} unreachable: {e}")
    failure = _probe_status_failure(p.name, r.status_code)
    return ProviderHealth(False, failure) if failure else ProviderHealth(True)


def _probe_status_failure(name: str, status_code: int) -> str | None:
    """Explain why a probe's HTTP status makes the provider unusable; None when it is usable."""
    if status_code == 401:
        return f"{name} rejected the API key (401)"
    if status_code in (429, 402):
        return f"{name} quota exhausted ({status_code})"
    if status_code >= 500:
        return f"{name} server error ({status_code})"
    return None


def rotation_chain(cfg: EvalConfig, providers: list[str] | None, exclude: list[str]) -> list[str]:
    """Resolve the effective provider order for a run."""
    excluded = set(exclude)
    if providers:
        order = [p for p in providers if p not in excluded and p in cfg.providers]
    else:
        order = [p for p in cfg.rotation_order if p not in excluded]
    return order


def pin_settings(provider: ProviderConfig) -> None:
    """Pin the app's custom-LLM lane to this provider (in-process runs).

    Mutates the shared settings singleton and invalidates the custom credential so
    the next graph build re-initializes against the new base URL/key/model.
    """
    if provider.lane != _DEFAULT_LANE:
        return
    # Deliberately deferred, against the repo's no-inline-imports rule: importing
    # app settings constructs and validates the whole singleton, which raises on
    # a missing env var. At module scope that would fire during `load_config` —
    # so `evals verify`, `cost`, `flaky` and `--help`, none of which touch the
    # app, would die on the environment instead of doing their (offline) job.
    # `_load_failure` exists precisely to explain that failure when a suite run
    # legitimately provokes it.
    from app.config.settings import settings
    from app.constants.providers import CredentialProviderName
    from app.services.providers.provider_credentials_service import invalidate_locally

    settings.DEV_LLM_BASE_URL = provider.base_url
    settings.DEV_LLM_API_KEY = provider.api_key
    settings.DEV_LLM_MODEL = provider.model
    if settings.GAIA_SIM_MODE:
        return
    # Drops the custom lane's resolved credential and lazy client, as a saved one would.
    invalidate_locally(CredentialProviderName.CUSTOM)
