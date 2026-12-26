"""OpenAI's prompt cache with real lifetimes, over blocks known only by fingerprint and size."""

from collections.abc import Sequence
from dataclasses import dataclass

STATIC_LIFETIME_SECONDS = 12 * 60 * 60
LIFETIME_SECONDS = 30 * 60


@dataclass(frozen=True)
class Block:
    """One input item; lifetime_seconds is set where the request puts a breakpoint after it."""

    fingerprint: str
    tokens: float
    lifetime_seconds: int | None = None


@dataclass(frozen=True)
class Read:
    """What one request took from the cache and what it had to write."""

    input_tokens: float
    cached_tokens: float
    #: The part written for 12 hours, which is billed at its own rate.
    long_written_tokens: float


@dataclass
class _Kept:
    expires_at: float
    lifetime_seconds: int


class PrefixCache:
    """Every prefix a request ended a breakpoint at, until its lifetime runs out unread."""

    def __init__(self) -> None:
        self._kept: dict[int, _Kept] = {}

    def send(
        self, root: tuple[str, str], head_tokens: float, blocks: Sequence[Block], at: float
    ) -> Read:
        """Read the longest live prefix of a request sent at time at, then keep its breakpoints."""
        prefix = hash(root)
        total, cached, long_end = head_tokens, 0.0, 0.0
        for index, block in enumerate(blocks):
            total += block.tokens
            prefix = hash((prefix, block.fingerprint))
            kept = self._kept.get(prefix)
            if kept is not None and at <= kept.expires_at:
                cached = total
                kept.expires_at = max(kept.expires_at, at + kept.lifetime_seconds)
            elif block.lifetime_seconds == STATIC_LIFETIME_SECONDS:
                long_end = total
            # The provider also keeps the request as a whole.
            lifetime = block.lifetime_seconds or (
                LIFETIME_SECONDS if index == len(blocks) - 1 else None
            )
            if lifetime is not None and (kept is None or at + lifetime > kept.expires_at):
                self._kept[prefix] = _Kept(at + lifetime, lifetime)
        return Read(total, cached, max(0.0, long_end - cached))
