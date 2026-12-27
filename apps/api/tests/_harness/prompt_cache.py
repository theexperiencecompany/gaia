"""What OpenAI's prompt cache would bill a run's recorded requests at, so a test can put a price on them.

It keeps every prefix a request ended a breakpoint at, and reads back the longest one the
next request opens with. Nothing expires, so price only requests sent within half an hour.
Live runs billed the same way (docs/llm-cache-measurements.md).
Tokens are JSON characters over 4: near enough to compare two versions, not to forecast a bill.
"""

from collections.abc import Mapping, Sequence
import hashlib
import json

from pydantic import BaseModel, JsonValue

from app.config.model_pricing import BilledTokens, calculate_token_cost

_CHARS_PER_TOKEN = 4
_MARK = "prompt_cache_breakpoint"


class _Request(BaseModel):
    """The parts of a request that decide what the cache can read."""

    model: str
    tools: list[JsonValue] | None = None
    instructions: JsonValue = None
    reasoning: JsonValue = None
    prompt_cache_key: str | None = None
    input: list[dict[str, JsonValue]]


def _unmarked(item: dict[str, JsonValue]) -> tuple[str, dict[str, JsonValue] | None]:
    """Return an input item as the cache compares it, and the breakpoint it ends at, if any."""
    content = item.get("content")
    if not isinstance(content, list):
        return json.dumps(item), None
    blocks = [block for block in content if isinstance(block, dict)]
    marks = [mark for block in blocks if isinstance(mark := block.get(_MARK), dict)]
    plain = [{k: v for k, v in block.items() if k != _MARK} for block in blocks]
    return json.dumps({**item, "content": plain}), next(iter(marks), None)


class PromptCache:
    """One provider's cache, kept across the requests of one test."""

    def __init__(self) -> None:
        self._kept: set[str] = set()

    def bill(self, body: Mapping[str, object]) -> BilledTokens:
        """Return what a request reads from the cache and writes to it, and keep what it wrote."""
        request = _Request.model_validate(body)
        prefix = hashlib.sha256(
            json.dumps(
                [
                    request.model,
                    request.tools,
                    request.instructions,
                    request.reasoning,
                    request.prompt_cache_key,
                ]
            ).encode()
        )
        chars = len(json.dumps(request.tools or []))
        if request.instructions is not None:
            chars += len(json.dumps(request.instructions))
        cached = long_lived = 0
        # OpenAI Responses does not record an implicit end-of-request cache entry on a
        # trailing additional_tools item, matching live gpt-6-luna probes.
        last_cacheable = next(
            (
                i
                for i in range(len(request.input) - 1, -1, -1)
                if request.input[i].get("type") != "additional_tools"
            ),
            -1,
        )
        for idx, item in enumerate(request.input):
            text, mark = _unmarked(item)
            prefix.update(text.encode())
            chars += len(text)
            if prefix.hexdigest() in self._kept:
                cached = chars
            elif mark is not None and mark.get("ttl") == "12h":
                long_lived = chars
            if mark is not None or idx == last_cacheable:
                self._kept.add(prefix.hexdigest())
        return BilledTokens(
            input_tokens=chars // _CHARS_PER_TOKEN,
            output_tokens=0,
            cached_tokens=cached // _CHARS_PER_TOKEN,
            cache_write_tokens=(chars - cached) // _CHARS_PER_TOKEN,
            cache_write_12h_tokens=max(0, long_lived - cached) // _CHARS_PER_TOKEN,
        )

    def price(self, bodies: Sequence[Mapping[str, object]], model: str) -> float:
        """Return what model bills for the input of bodies, in millionths of a dollar."""
        costs = [calculate_token_cost(model, self.bill(body)) for body in bodies]
        return sum(cost.total_cost for cost in costs if cost is not None) * 1_000_000
