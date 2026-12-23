"""What OpenAI's usage blocks say about the prompt cache; its SDK's types and LangChain's predate it."""

from pydantic import ConfigDict

from app.models.wire_models import WireModel


class _WriteLifetimes(WireModel):
    model_config = ConfigDict(extra="ignore")

    ttl_12h_tokens: int | None = None


class OpenAIInputDetails(WireModel):
    """The input details of a Responses or a chat completion usage block, which name the cache alike."""

    model_config = ConfigDict(extra="ignore")

    cached_tokens: int | None = None
    #: None on a model that bills no cache writes.
    cache_write_tokens: int | None = None
    cache_write_tokens_details: _WriteLifetimes | None = None

    @property
    def cache_write_12h_tokens(self) -> int:
        """Return the written tokens kept for 12 hours; the rest were kept for the default 30 minutes."""
        lifetimes = self.cache_write_tokens_details
        return (lifetimes.ttl_12h_tokens or 0) if lifetimes else 0
