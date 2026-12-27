"""What a comms thread sheds when its chat wakes after a quiet spell.

A warm thread is append-only: the provider re-reads it at a tenth of the price, and any
change bills it whole again. Once that cache has expired the next request is billed in
full either way, so what only an earlier turn needed is dropped for free.
"""

from collections.abc import Sequence
from datetime import datetime, timedelta
import re
from typing import Final, TypedDict, cast

from langchain_core.messages import AnyMessage, RemoveMessage, ToolMessage


class _ActivationArtifact(TypedDict, total=False):
    """Activation artifact carried on an activate_integration ToolMessage."""

    activated_integration: object


from app.agents.context.slots import PRESENCE_NOTE_MARKER, PromptSlot, has_marker, slot_of
from app.agents.workspace.offload import OffloadInfo, read_offload
from app.constants.agents import AgentTag
from app.constants.conversation import USER_MESSAGE_OPENING
from app.constants.execute import ACTIVATE_INTEGRATION_TOOL_NAME
from app.constants.llm_ledger import PROMPT_CACHE_LIFETIME_SECONDS

#: How to deliver one result: spent once the turn that reported it has replied.
_DELIVERY_INSTRUCTIONS = re.compile(
    rf"\s{{0,2}}<{AgentTag.DELIVERY_INSTRUCTIONS}>.*?</{AgentTag.DELIVERY_INSTRUCTIONS}>", re.DOTALL
)
#: Settled executor tool results longer than this are trimmed on wake after the cache expires.
EXECUTOR_COLD_TOOL_MAX_CHARS: Final = 1_500
EXECUTOR_COLD_TOOL_HEAD_CHARS: Final = 800
EXECUTOR_COLD_TRIM_MARKER: Final = "[trimmed on wake:"
_EXECUTOR_KEPT_TOOLS: Final = frozenset(
    {ACTIVATE_INTEGRATION_TOOL_NAME, "retrieve_tools", "finish_task", "ask_user"}
)
_STALE_NOTE_SLOTS: Final = frozenset({PromptSlot.MEMORY_RECALL, PromptSlot.MEMORY_CORE})


def cache_expired(written_at: str | None, now: datetime) -> bool:
    """Return whether a thread last written at written_at (ISO, None when never) has outlived its prompt cache."""
    if written_at is None:
        return False
    quiet = now - datetime.fromisoformat(written_at)
    return quiet > timedelta(seconds=PROMPT_CACHE_LIFETIME_SECONDS)


def _stale_clock_ids(thread: Sequence[AnyMessage]) -> set[str]:
    """Return ids of all PromptSlot.TIME messages except the latest one in thread."""
    clocks = [
        message.id for message in thread if message.id and slot_of(message) is PromptSlot.TIME
    ]
    return set(clocks[:-1])


def spent_notes(
    thread: Sequence[AnyMessage], arriving: Sequence[AnyMessage]
) -> list[AnyMessage | RemoveMessage]:
    """Return the update that sheds earlier turns' recall/core/time/presence notes and delivery instructions.

    Every turn writes its own recall note and refreshes unchanged core memory on wake, so older
    copies only repeat them or go stale. A message arriving again replaces its own copy and is
    left alone, as is what the user wrote.
    """
    returning = {message.id for message in arriving}
    stale_clocks = _stale_clock_ids(thread)
    update: list[AnyMessage | RemoveMessage] = []
    for message in thread:
        if message.id is None or message.id in returning:
            continue
        if (
            slot_of(message) in _STALE_NOTE_SLOTS
            or message.id in stale_clocks
            or has_marker(message, PRESENCE_NOTE_MARKER)
        ):
            update.append(RemoveMessage(id=message.id))
        elif (
            message.type == "human"
            and isinstance(message.content, str)
            and not USER_MESSAGE_OPENING.match(message.content)
        ):
            text = _DELIVERY_INSTRUCTIONS.sub("", message.content)
            if text != message.content:
                update.append(message.model_copy(update={"content": text}))
    return update


def stale_executor_history(thread: Sequence[AnyMessage]) -> list[AnyMessage | RemoveMessage]:
    """Return updates that drop stale recall/core/time/presence notes and trim large settled tool outputs on wake.

    Preserves leading slots, human/assistant messages, multimodal tool blocks,
    and activation/discovery/terminal tools so still_active() and prior answers stay intact.
    """
    stale_clocks = _stale_clock_ids(thread)
    update: list[AnyMessage | RemoveMessage] = []
    for message in thread:
        if message.id is None:
            continue
        if (
            slot_of(message) in _STALE_NOTE_SLOTS
            or message.id in stale_clocks
            or has_marker(message, PRESENCE_NOTE_MARKER)
        ):
            update.append(RemoveMessage(id=message.id))
            continue
        if not isinstance(message, ToolMessage):
            continue
        if message.name in _EXECUTOR_KEPT_TOOLS:
            continue
        artifact: _ActivationArtifact | None = (
            cast(_ActivationArtifact, message.artifact)
            if isinstance(message.artifact, dict)
            else None
        )
        if artifact is not None and artifact.get("activated_integration"):
            continue
        text = message.content
        if (
            not isinstance(text, str)
            or len(text) <= EXECUTOR_COLD_TOOL_MAX_CHARS
            or EXECUTOR_COLD_TRIM_MARKER in text
        ):
            continue
        offload: OffloadInfo | None = read_offload(message)
        tail = (
            f"full output is at {offload['path']}]"
            if offload is not None
            else "re-run or re-read if exact detail is needed]"
        )
        suffix = (
            f"\n... {EXECUTOR_COLD_TRIM_MARKER} {len(text):,} -> "
            f"{EXECUTOR_COLD_TOOL_HEAD_CHARS} chars after idle; {tail}"
        )
        update.append(
            message.model_copy(
                update={"content": f"{text[:EXECUTOR_COLD_TOOL_HEAD_CHARS]}{suffix}"}
            )
        )
    return update
