"""What a vector fill measures and writes, shared by every fill and the scripts that report them."""

from dataclasses import dataclass
from typing import Final

from app.constants.memory import HOSTED_EMBEDDING_MODEL

PAGE: Final = 256
# OpenAI bills tokens; English text averages ~4 characters a token.
CHARS_PER_TOKEN: Final = 4
USD_PER_MILLION_TOKENS: Final = {HOSTED_EMBEDDING_MODEL.name: 0.02}


@dataclass
class Tally:
    """What one source needs and what a run did."""

    seen: int = 0
    present: int = 0
    copy: int = 0
    embed: int = 0
    embed_chars: int = 0
    written: int = 0

    @property
    def est_tokens(self) -> int:
        """Tokens the embeds would bill."""
        return self.embed_chars // CHARS_PER_TOKEN

    def est_usd(self, model: str) -> float:
        """Cost of the embeds under model; zero for a model that is not billed."""
        return self.est_tokens * USD_PER_MILLION_TOKENS.get(model, 0.0) / 1_000_000
