"""Harness-owned playbook decision: a briefed workflow run cannot end without one.

playbook_decision_pending is checked before the executor's stop is honoured,
over current_delegation rather than the whole thread: the executor's thread
spans every delegation, and counting the thread let delegation two inherit
delegation one's decision. Whether the work itself is done is the finish
gate's call (outcome_review.finish_gate).
"""

from __future__ import annotations

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage

from app.agents.core.delegation_window import current_delegation, is_playbook_nudge
from app.agents.core.subagents.call_record import tool_call_failed
from app.agents.llm.multimodal import extract_text_content
from app.constants.agents import PLAYBOOK_CHECK_TAG, PLAYBOOK_DECISION_TOOL_NAMES
from app.constants.general import FINISH_TASK_NAME
from app.override.langgraph_bigtool.utils import State


def _briefed(task_text: str) -> bool:
    """Return whether the brief opens a paragraph with the tag.

    The same string quoted inside a user's own request does not.
    """
    return any(line.strip() == PLAYBOOK_CHECK_TAG for line in task_text.splitlines())


def playbook_nudges_spent(state: State) -> int:
    """Decision nudges already injected into the CURRENT delegation."""
    return sum(1 for message in current_delegation(state) if is_playbook_nudge(message))


def _is_stop(message: AnyMessage) -> bool:
    """Return whether this is a plain-text reply or a finish_task result.

    The executor's two ways to end a run. A tool-calling turn is not a stop.
    """
    if isinstance(message, AIMessage):
        return not message.tool_calls
    return isinstance(message, ToolMessage) and message.name == FINISH_TASK_NAME


def playbook_decision_pending(state: State) -> bool:
    """Return whether this delegation was briefed but is stopping without a decision.

    The brief is recognised by its tag on the task turn. A decision is a
    call to a decision tool whose result is not an error envelope — a
    refused write_playbook leaves the run exactly where it was.
    """
    delegation = current_delegation(state)
    if not delegation:
        return False
    task, last = delegation[0], delegation[-1]
    if not isinstance(task, HumanMessage) or not _briefed(extract_text_content(task.content)):
        return False
    if not _is_stop(last):
        return False
    return not any(
        isinstance(m, ToolMessage)
        and m.name in PLAYBOOK_DECISION_TOOL_NAMES
        and not tool_call_failed(m)
        for m in delegation
    )
