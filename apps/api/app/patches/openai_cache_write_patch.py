"""Keep the prompt-cache writes OpenAI reports, which langchain-openai drops from usage_metadata.

A token written to the cache is billed at 1.25x input (2.5x for a 12 hour write), so a reply
without the count is priced too low. langchain-openai 1.3.3 reads neither usage shape's
cache_write_tokens; 1.3.5 keeps the total as cache_creation, and no version keeps the share
written for 12 hours. Both go on input_token_details here, under the names below. Drop once
the library keeps both; fails loudly if a converter it wraps is gone.
"""

from collections.abc import Callable

from langchain_core.messages.ai import InputTokenDetails, UsageMetadata
from langchain_openai.chat_models import base
from pydantic import BaseModel, ConfigDict

#: LangChain's own name for tokens written to the cache.
CACHE_WRITE_DETAIL = "cache_creation"
#: The part of them written for 12 hours; the rest was written for 30 minutes.
CACHE_WRITE_12H_DETAIL = "cache_creation_12h"

#: Each converter langchain-openai turns a usage block with, and where that block keeps its input details.
_CONVERTERS = {
    "_create_usage_metadata": "prompt_tokens_details",
    "_create_usage_metadata_responses": "input_tokens_details",
}
Converter = Callable[..., UsageMetadata]

_originals: dict[str, Converter] = {}


class _WriteLifetimes(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ttl_12h_tokens: int | None = None


class _InputDetails(BaseModel):
    """The cache-write counts of an OpenAI usage block's input details."""

    model_config = ConfigDict(extra="ignore")

    cache_write_tokens: int | None = None
    cache_write_tokens_details: _WriteLifetimes | None = None


def _keeping_cache_writes(name: str) -> Converter:
    """Wrap one converter so the metadata it returns also carries the block's cache writes."""
    details_key = _CONVERTERS[name]

    def convert(
        oai_token_usage: dict[str, object], service_tier: str | None = None
    ) -> UsageMetadata:
        metadata = _originals[name](oai_token_usage, service_tier)
        details = _InputDetails.model_validate(oai_token_usage.get(details_key) or {})
        if details.cache_write_tokens is None:
            return metadata
        lifetimes = details.cache_write_tokens_details or _WriteLifetimes()
        written: dict[str, int] = {
            CACHE_WRITE_DETAIL: details.cache_write_tokens,
            CACHE_WRITE_12H_DETAIL: lifetimes.ttl_12h_tokens or 0,
        }
        kept: InputTokenDetails = metadata.get("input_token_details") or InputTokenDetails()
        # LangChain documents provider keys here and declares only its own.
        metadata["input_token_details"] = {**kept, **written}
        return metadata

    return convert


def apply() -> None:
    if _originals:
        return
    for name in _CONVERTERS:
        original: Converter | None = getattr(base, name, None)
        if original is None:
            raise AttributeError(f"langchain_openai has no {name}; patch is stale")
        _originals[name] = original
        setattr(base, name, _keeping_cache_writes(name))
