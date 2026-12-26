"""What OpenAI's prompt cache would bill a run's recorded requests at, so a test can put a price on them.

It keeps every prefix a request ended a breakpoint at, and reads back the longest one the
next request opens with. Live runs billed the same way (docs/llm-cache-measurements.md).
Tokens are JSON characters over 4: near enough to compare two versions, not to forecast a bill.
"""

from collections.abc import Sequence
import hashlib
import json
from typing import Any

from app.config.model_pricing import BilledTokens, calculate_token_cost

_CHARS_PER_TOKEN = 4
_MARK = "prompt_cache_breakpoint"


def _unmarked(item: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """Return an input item as the cache compares it, and the breakpoint it ends at, if any."""
    content = item.get("content")
    if not isinstance(content, list):
        return json.dumps(item), None
    mark = next((block[_MARK] for block in content if _MARK in block), None)
    plain = [{k: v for k, v in block.items() if k != _MARK} for block in content]
    return json.dumps({**item, "content": plain}), mark


class PromptCache:
    """One provider's cache, kept across the requests of one test."""

    def __init__(self) -> None:
        self._kept: set[str] = set()

    def bill(self, body: dict[str, Any]) -> BilledTokens:
        """Return what a request reads from the cache and writes to it, and keep what it wrote."""
        prefix = hashlib.sha256(json.dumps([body["model"], body.get("tools")]).encode())
        chars = len(json.dumps(body.get("tools") or []))
        cached = long_lived = 0
        for item in body["input"]:
            text, mark = _unmarked(item)
            prefix.update(text.encode())
            chars += len(text)
            if prefix.hexdigest() in self._kept:
                cached = chars
            elif mark is not None and mark.get("ttl") == "12h":
                long_lived = chars
            if mark is not None or item is body["input"][-1]:
                self._kept.add(prefix.hexdigest())
        return BilledTokens(
            input_tokens=chars // _CHARS_PER_TOKEN,
            output_tokens=0,
            cached_tokens=cached // _CHARS_PER_TOKEN,
            cache_write_tokens=(chars - cached) // _CHARS_PER_TOKEN,
            cache_write_12h_tokens=long_lived // _CHARS_PER_TOKEN,
        )

    def price(self, bodies: Sequence[dict[str, Any]], model: str) -> float:
        """Return what model bills for the input of bodies, in millionths of a dollar."""
        costs = [calculate_token_cost(model, self.bill(body)) for body in bodies]
        return sum(cost.total_cost for cost in costs if cost is not None) * 1_000_000
