"""OpenRouter's own billing record for a generation, with an on-disk cache.

Shared by the backfill scripts: both ask what a call really cost, both must not
re-ask for ids they have already resolved, and both must survive interruption.
One copy, so the retry and caching rules cannot drift apart between them.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping
import json
import os
from pathlib import Path

import httpx
from pydantic import BaseModel

from app.constants.llm import OPENROUTER_BYOK_KEY
from app.services.llm_metering import reported_spend
from shared.py.wide_events import log

OPENROUTER_URL = "https://openrouter.ai/api/v1/generation"
_LOOKUP_CONCURRENCY = 5
_LOOKUP_ATTEMPTS = 4
# Every generation id OpenRouter issues opens with this; the ledger also keeps other
# lanes' response ids (a direct OpenAI call's), which OpenRouter answers with a 400.
OPENROUTER_GENERATION_ID_PREFIX = "gen-"
# Answers that say "ask again later": OpenRouter's own request timeout and rate limit.
_RETRY_LATER_STATUSES = frozenset({408, 429})


class GenerationRecord(BaseModel):
    """OpenRouter's own billing record for one generation."""

    total_cost: float = 0.0
    provider_name: str = "unknown"
    is_byok: bool = False
    upstream_inference_cost: float | None = None

    def stated_spend(self) -> float | None:
        """Return what the call cost us, by the one rule a live reply's usage is read by."""
        return reported_spend(
            {
                "cost": self.total_cost,
                OPENROUTER_BYOK_KEY: self.is_byok,
                "cost_details": {"upstream_inference_cost": self.upstream_inference_cost},
            }
        )

    @property
    def spend(self) -> float:
        """What the call cost us; _lookup_generation keeps no record that states none."""
        spend = self.stated_spend()
        if spend is None:
            raise ValueError(f"OpenRouter generation record states no spend: {self!r}")
        return spend


class _Lookup(BaseModel):
    """Generation lookup outcome; resolved=False (network/5xx exhausted) must not be cached.

    A 404 is resolved with record None: OpenRouter will never know that id again.
    """

    resolved: bool
    record: GenerationRecord | None = None


async def _lookup_generation(
    client: httpx.AsyncClient, api_key: str, generation_id: str, gate: asyncio.Semaphore
) -> _Lookup:
    """Ask OpenRouter what one generation really cost, with backoff on 408/429/5xx."""
    async with gate:
        for attempt in range(_LOOKUP_ATTEMPTS):
            try:
                response = await client.get(
                    OPENROUTER_URL,
                    params={"id": generation_id},
                    headers={"Authorization": f"Bearer {api_key}"},
                )
            except httpx.HTTPError:
                await asyncio.sleep(0.8 * (attempt + 1))
                continue
            if response.status_code in _RETRY_LATER_STATUSES or response.status_code >= 500:
                await asyncio.sleep(1.2 * (attempt + 1))
                continue
            if response.status_code == 404:
                # OpenRouter drops old generations; unverifiable, not a failure.
                return _Lookup(resolved=True, record=None)
            response.raise_for_status()
            data = response.json().get("data")
            record = GenerationRecord.model_validate(data) if data else None
            if record is not None and record.stated_spend() is None:
                # A BYOK record without the upstream charge says only what OpenRouter's fee was.
                log.warning(
                    "[backfill] generation states no spend",
                    error_type="openrouter_no_spend",
                    generation_id=generation_id,
                )
                return _Lookup(resolved=True, record=None)
            return _Lookup(resolved=True, record=record)
    log.warning(
        "[backfill] generation lookup exhausted its retries",
        error_type="openrouter_unreachable",
        generation_id=generation_id,
    )
    return _Lookup(resolved=False)


def _read_cache(path: Path) -> dict[str, GenerationRecord | None]:
    """Load the cached records; one cached before records kept is_byok is dropped, to be asked again."""
    if not path.exists():
        return {}
    raw = json.loads(path.read_text())
    return {
        key: GenerationRecord.model_validate(value) if value else None
        for key, value in raw.items()
        if not value or OPENROUTER_BYOK_KEY in value
    }


def default_cache_dir() -> Path:
    """Where resolved generations are cached between runs.

    Under the invoking user's cache home, not a shared temp directory: a
    world-writable path would let anyone pre-create it and decide what this
    backfill believes a call cost, which is written to usage_daily. Ephemeral
    either way — it only makes a re-run cheaper.
    """
    xdg = os.environ.get("XDG_CACHE_HOME")
    return (Path(xdg) if xdg else Path.home() / ".cache") / "gaia-true-cost"


def _write_cache(path: Path, known: Mapping[str, GenerationRecord | None]) -> None:
    # 0o700: same reason as _default_cache_dir — nobody else gets to write what
    # this run reads back as the real cost of a call.
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(json.dumps({k: (v.model_dump() if v else None) for k, v in known.items()}))


async def resolve_generations(
    client: httpx.AsyncClient,
    api_key: str,
    generation_ids: Iterable[str],
    cache_path: Path,
) -> dict[str, GenerationRecord | None]:
    """Resolve every OpenRouter generation id in calls, reusing the day's cache file.

    An id another lane issued is not OpenRouter's to price, so it is never asked about.
    """
    known = _read_cache(cache_path)
    ours = {gid for gid in generation_ids if gid.startswith(OPENROUTER_GENERATION_ID_PREFIX)}
    todo = sorted(ours - set(known))
    if not todo:
        return known
    gate = asyncio.Semaphore(_LOOKUP_CONCURRENCY)
    lookups = await asyncio.gather(
        *(_lookup_generation(client, api_key, gen_id, gate) for gen_id in todo)
    )
    for gen_id, lookup in zip(todo, lookups, strict=True):
        if lookup.resolved:
            known[gen_id] = lookup.record
    _write_cache(cache_path, known)
    return known
