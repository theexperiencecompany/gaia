"""The one owner of how a conversation's LangGraph checkpoint threads are named.

Checkpoint rows carry no user id, so the thread id is the only thing that says whose they are.
Every lane's id is built here, and a delete selects by these exact names: matching part of a
thread id reaches other people's conversations.
"""

from collections.abc import Sequence
from typing import NamedTuple
from uuid import UUID

from app.constants.general import (
    EXECUTOR_THREAD_PREFIX,
    SPAWN_THREAD_PREFIX,
    WORKFLOW_THREAD_PREFIX,
)


class OwnedThreads(NamedTuple):
    """The checkpoint threads some conversations own: whole ids, and what their spawns' ids start with."""

    thread_ids: list[str]
    spawn_prefixes: list[str]


def executor_thread_id(conversation_id: str) -> str:
    """Return the thread the executor keeps for a conversation."""
    return f"{EXECUTOR_THREAD_PREFIX}{conversation_id}"


def spawn_thread_id(conversation_id: str, tool_call_id: str) -> str:
    """Return the thread of one spawned subagent, never reused by another call."""
    return f"{SPAWN_THREAD_PREFIX}{conversation_id}_{tool_call_id}"


def workflow_thread_id(thread_id: str) -> str:
    """Return the thread the workflow builder keeps for the lane that called it."""
    return f"{WORKFLOW_THREAD_PREFIX}{thread_id}"


def threads_owned_by(conversation_ids: Sequence[str]) -> OwnedThreads:
    """Return every thread these conversations own, across all lanes."""
    lanes = [
        lane
        for conversation_id in conversation_ids
        for lane in (conversation_id, executor_thread_id(conversation_id))
    ]
    spawns = [spawn_thread_id(conversation_id, "") for conversation_id in conversation_ids]
    return OwnedThreads(
        thread_ids=[*lanes, *map(workflow_thread_id, lanes)],
        spawn_prefixes=[*spawns, *map(workflow_thread_id, spawns)],
    )


def is_conversation_id(value: str) -> bool:
    """Whether value is a canonical uuid, the one shape that can never read as another chat's thread."""
    try:
        return str(UUID(value)) == value
    except ValueError:
        return False
