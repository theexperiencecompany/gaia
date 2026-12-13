"""Exactly-once proxied calls: each call is claimed by (thread, tool call id) before it runs.

A superstep replayed after a crash, and a resumed run, re-issue the tool calls
their checkpoint holds under the same ids; the claim answers them from the
stored result instead of acting twice. A claim with no result yet was cut off
mid-call, so its effect is unknown and the caller is told to check it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
import json

from pydantic import BaseModel, JsonValue
from pydantic_core import to_jsonable_python

from app.constants.execute import (
    DOC_CREATE_CLAIM_KEY_PREFIX,
    DOC_CREATE_CLAIM_TTL_SECONDS,
    DOC_CREATE_TOOLS,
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
    """One proxied call's claim on its (thread, tool call id)."""

    thread_id: str
    call_id: str

    @property
    def _key(self) -> str:
        return f"{EFFECT_CLAIM_KEY_PREFIX}{self.thread_id}:{self.call_id}"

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


def _doc_text(args: Mapping[str, object], *names: str) -> str:
    """First non-empty string among args[names], or ""."""
    for name in names:
        value = args.get(name)
        if isinstance(value, str) and value:
            return value
    return ""


def doc_create_key(
    user_id: str,
    workflow_id: str,
    tool_name: str,
    args: Mapping[str, object],
    account_id: str = "",
) -> str:
    """The logical identity of one document create: same user, workflow, account, title and content.

    account_id is the resolved connected-account id for a non-primary account
    ("" for the primary): the same document requested in another account is a
    different create and must not answer with the first account's document.
    """
    title = " ".join(_doc_text(args, "title", "name").lower().split())
    content = _doc_text(args, "markdown_text", "content", "text", "body")
    if content:
        digest = hashlib.sha256(content.encode()).hexdigest()
    else:
        canonical = json.dumps(args, sort_keys=True, default=str).encode()
        digest = hashlib.sha256(canonical).hexdigest()
    return (
        f"{DOC_CREATE_CLAIM_KEY_PREFIX}{user_id}:{workflow_id}:{tool_name}:"
        f"{account_id}:{title}:{digest}"
    )


async def claimed_doc_create(key: str) -> StoredEffect | None:
    """The completed create recorded under key, or None when this content was never created."""
    stored = await redis_cache.client.get(key)
    if not stored:
        return None
    return StoredEffect.model_validate_json(stored)


#: Doc-create tools per integration, for scoping claim purges to one integration.
_DOC_CREATE_TOOLS_BY_INTEGRATION: dict[str, frozenset[str]] = {
    "google_docs": DOC_CREATE_TOOLS,
}


async def purge_doc_create_claims(user_id: str, integration_id: str) -> None:
    """Drop one integration's primary-scoped doc-create claims for a user."""
    tools = _DOC_CREATE_TOOLS_BY_INTEGRATION.get(integration_id)
    if not tools:
        return
    prefix = f"{DOC_CREATE_CLAIM_KEY_PREFIX}{user_id}:"
    client = redis_cache.client
    keys = [
        key
        async for key in client.scan_iter(match=f"{prefix}*")
        if _is_primary_doc_claim(key, prefix, tools)
    ]
    if keys:
        await client.delete(*keys)


def _is_primary_doc_claim(key: str, prefix: str, tools: frozenset[str]) -> bool:
    """Whether a claim key is a primary-account create for one of `tools`."""
    parts = key[len(prefix) :].split(":")
    # workflow:tool:account:title:digest (prefix already consumed user) —
    # account is the 3rd segment even when the title contains colons.
    return len(parts) >= 3 and parts[1] in tools and parts[2] == ""


async def keep_doc_create(key: str, effect: StoredEffect) -> None:
    """Record a completed create under its logical key. Oversize results are not kept."""
    stored = effect.model_dump_json()
    if len(stored) > EFFECT_RESULT_MAX_CHARS:
        return
    await redis_cache.client.set(key, stored, ex=DOC_CREATE_CLAIM_TTL_SECONDS)
