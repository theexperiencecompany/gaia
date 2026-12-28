"""Exactly-once proxied calls: each call is claimed by (scope, call id) before it runs.

In a graph run the scope is the thread and the id the tool call's: a superstep
replayed after a crash, and a resumed run, re-issue the tool calls their checkpoint
holds under the same ids. An outside app's scope is its grant, and the id its own
idempotency key. Either way the claim answers a repeat from the stored result instead
of acting twice. A claim with no result yet was cut off mid-call, or is still running,
so its effect is unknown and the caller is told to check it. The claim holds the digest
of the call it was taken for, so a key reused for another call is refused, never answered.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
import hashlib
import json
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter
from pydantic_core import to_jsonable_python

from app.constants.execute import (
    DOC_CREATE_CLAIM_KEY_PREFIX,
    DOC_CREATE_CLAIM_TTL_SECONDS,
    EFFECT_CLAIM_KEY_PREFIX,
    EFFECT_CLAIM_TTL_SECONDS,
    EFFECT_RESULT_MAX_CHARS,
)
from app.db.redis import redis_cache
from app.models.execute_models import DispatchError, DispatchErrorKind, Exposure
from app.models.stream_events import ToolRunOutcome
from app.services.hil.fingerprint import canonical_digest


class StoredEffect(BaseModel):
    """A claimed call's result as kept under its claim: its output, or that it was too large to keep."""

    resolved_name: str
    output: JsonValue
    account: str | None = None
    #: What the tool's message carried beside its text, such as a command's exit code.
    artifact: Annotated[ToolRunOutcome | JsonValue, Field(union_mode="left_to_right")] = None
    #: The call it is the result of; None only on a result kept before the digest existed.
    call_digest: str | None = None

    @classmethod
    def of(
        cls, resolved_name: str, output: object, account: str | None, *, artifact: object = None
    ) -> StoredEffect:
        """Keep a tool's output in its JSON form, the form a replay hands back."""
        return cls(
            resolved_name=resolved_name,
            output=to_jsonable_python(output, fallback=str),
            account=account,
            artifact=to_jsonable_python(artifact, fallback=str),
        )


class _InFlight(BaseModel):
    """A claim's value while its call runs: which call holds it."""

    model_config = ConfigDict(extra="forbid")

    call_digest: str


_CLAIM_VALUE: TypeAdapter[StoredEffect | _InFlight] = TypeAdapter(StoredEffect | _InFlight)


def call_digest(resolved_name: str, args: dict[str, object], account: str | None) -> str:
    """Return the identity of one call: the tool, its validated arguments, the account it names."""
    return canonical_digest({"tool": resolved_name, "args": args, "account": account})


def app_scope(grant_id: str, user_id: str | None) -> str:
    """Return the claim scope of an outside app's idempotency keys: its grant, for that user."""
    return f"app:{grant_id}:{user_id}"


def _claim_key(scope: str, call_id: str) -> str:
    return f"{EFFECT_CLAIM_KEY_PREFIX}{scope}:{call_id}"


async def forget_claims(scope: str, call_ids: Collection[str]) -> None:
    """Drop the claims these calls left; only for calls that will never be made again."""
    if call_ids:
        await redis_cache.client.delete(*(_claim_key(scope, call_id) for call_id in call_ids))


@dataclass(frozen=True)
class EffectClaim:
    """One call's claim on its (scope, call id): a run's thread, or an outside app's grant.

    call_digest is the call (see call_digest) the id is claimed for.
    """

    scope: str
    call_id: str
    call_digest: str

    @property
    def _key(self) -> str:
        return _claim_key(self.scope, self.call_id)

    async def take(self) -> StoredEffect | None:
        """Claim the call; None when this is its first run, else what the earlier run left.

        The id claimed for another call raises EffectKeyReused; an earlier run cut off
        mid-call, or still running, left no result and raises EffectInterrupted.
        """
        client = redis_cache.client
        in_flight = _InFlight(call_digest=self.call_digest).model_dump_json()
        if await client.set(self._key, in_flight, nx=True, ex=EFFECT_CLAIM_TTL_SECONDS):
            return None
        stored = await client.get(self._key)
        if not stored:
            # Expired since, or held by a run from before the digest, whose in-flight value is "".
            raise EffectInterrupted
        claimed = _CLAIM_VALUE.validate_json(stored)
        if claimed.call_digest is not None and claimed.call_digest != self.call_digest:
            raise EffectKeyReused
        if isinstance(claimed, _InFlight):
            raise EffectInterrupted
        return claimed

    async def keep(self, effect: StoredEffect) -> None:
        """Store the call's result under its claim, or a note that it ran when it is too large."""
        effect = effect.model_copy(update={"call_digest": self.call_digest})
        stored = effect.model_dump_json()
        if len(stored) > EFFECT_RESULT_MAX_CHARS:
            stored = effect.model_copy(
                update={
                    "output": (
                        f"'{effect.resolved_name}' already ran in this run; its result was "
                        "too large to keep. Read what it produced instead of running it again."
                    ),
                    "artifact": None,
                }
            ).model_dump_json()
        await redis_cache.client.set(self._key, stored, ex=EFFECT_CLAIM_TTL_SECONDS)

    async def release(self) -> None:
        """Give the claim back: the call did not act, or failed in a known way, so a retry decides afresh."""
        await redis_cache.client.delete(self._key)


class EffectInterrupted(Exception):
    """The call was claimed by a run that stopped before it finished; its effect is unknown."""


class EffectKeyReused(Exception):
    """The call id is claimed by a different call; this one must not run, nor be answered from it."""


#: What each kind of caller is told when a claimed call has no result to replay.
_INTERRUPTED_DETAIL: dict[Exposure, str] = {
    Exposure.INTERNAL: "'{name}' was sent before this run restarted, and its result was lost.",
    Exposure.EXTERNAL: (
        "A call to '{name}' under this idempotency key is still running, or stopped "
        "before it returned."
    ),
}


def key_reused(resolved_name: str) -> DispatchError:
    """Refuse a call whose id is claimed by another call (EffectKeyReused)."""
    return DispatchError(
        kind=DispatchErrorKind.IDEMPOTENCY_KEY_REUSED,
        detail=(
            "This idempotency key was already used for a different call; "
            f"'{resolved_name}' was not run."
        ),
        hint=(
            "Use a new idempotency key for each distinct call. Reuse a key only "
            "to retry the exact same call with the same arguments."
        ),
    )


def interrupted(resolved_name: str, exposure: Exposure) -> DispatchError:
    """Refuse a call whose claim holds no result to replay (EffectInterrupted)."""
    return DispatchError(
        kind=DispatchErrorKind.INTERRUPTED,
        detail=_INTERRUPTED_DETAIL[exposure].format(name=resolved_name),
        hint=(
            "It may or may not have taken effect. Check its effect with a read before "
            "running it again: an identical retry can duplicate it."
        ),
    )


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

    account_id is the producing account's connected-account id ("" only when
    no account was resolved): the same document requested in another account
    is a different create and must not answer with the first account's result.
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


async def keep_doc_create(key: str, effect: StoredEffect) -> None:
    """Record a completed create under its logical key. Oversize results are not kept."""
    stored = effect.model_dump_json()
    if len(stored) > EFFECT_RESULT_MAX_CHARS:
        return
    await redis_cache.client.set(key, stored, ex=DOC_CREATE_CLAIM_TTL_SECONDS)
