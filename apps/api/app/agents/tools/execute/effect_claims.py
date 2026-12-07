"""Exactly-once proxied calls: each call is claimed by (scope, call id) before it runs.

In a graph run the scope is the thread and the id the tool call's: a superstep
replayed after a crash, and a resumed run, re-issue the tool calls their checkpoint
holds under the same ids. An outside app's scope is its grant, and the id its own
idempotency key. Either way the claim answers a repeat from the stored result instead
of acting twice. A claim with no result yet was cut off mid-call, or is still running,
so its effect is unknown and the caller is told to check it.
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel, JsonValue
from pydantic_core import to_jsonable_python

from app.constants.execute import (
    EFFECT_CLAIM_KEY_PREFIX,
    EFFECT_CLAIM_TTL_SECONDS,
    EFFECT_RESULT_MAX_CHARS,
)
from app.db.redis import redis_cache

#: A claim's value while its call runs.
_IN_FLIGHT = ""


class StoredEffect(BaseModel):
    """A claimed call's result as kept under its claim: its output, or that it was too large to keep."""

    resolved_name: str
    output: JsonValue
    account: str | None = None

    @classmethod
    def of(cls, resolved_name: str, output: object, account: str | None) -> StoredEffect:
        """Keep a tool's output in its JSON form, the form a replay hands back."""
        return cls(
            resolved_name=resolved_name,
            output=to_jsonable_python(output, fallback=str),
            account=account,
        )


@dataclass(frozen=True)
class EffectClaim:
    """One proxied call's claim on its (scope, call id): a run's thread, or an outside app's grant."""

    scope: str
    call_id: str

    @property
    def _key(self) -> str:
        return f"{EFFECT_CLAIM_KEY_PREFIX}{self.scope}:{self.call_id}"

    async def take(self) -> StoredEffect | None:
        """Claim the call; None when this is its first run, else what the earlier run left.

        An earlier run cut off mid-call left no result: raises EffectInterrupted.
        """
        client = redis_cache.client
        if await client.set(self._key, _IN_FLIGHT, nx=True, ex=EFFECT_CLAIM_TTL_SECONDS):
            return None
        stored = await client.get(self._key)
        if not stored:
            raise EffectInterrupted
        return StoredEffect.model_validate_json(stored)

    async def keep(self, effect: StoredEffect) -> None:
        """Store the call's result under its claim, or a note that it ran when it is too large."""
        stored = effect.model_dump_json()
        if len(stored) > EFFECT_RESULT_MAX_CHARS:
            stored = effect.model_copy(
                update={
                    "output": (
                        f"'{effect.resolved_name}' already ran in this run; its result was "
                        "too large to keep. Read what it produced instead of running it again."
                    )
                }
            ).model_dump_json()
        await redis_cache.client.set(self._key, stored, ex=EFFECT_CLAIM_TTL_SECONDS)

    async def release(self) -> None:
        """Give the claim back: the call paused before acting, and its resume decides afresh."""
        await redis_cache.client.delete(self._key)


class EffectInterrupted(Exception):
    """The call was claimed by a run that stopped before it finished; its effect is unknown."""
