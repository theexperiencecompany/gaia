"""The capability eval drives the executor on the production segment driver and records its calls."""

from typing import Any, cast
from unittest.mock import patch

from langchain_core.messages import AIMessage, AnyMessage
import pytest
from scripts.evals.suites import capability

from app.agents.core.subagents.subagent_runner import SubagentExecutionContext, SubagentOutcome


def _card(tool_call_id: str, tool_name: str, inputs: dict[str, object]) -> dict[str, object]:
    return {
        "tool_data": {
            "tool_name": "tool_calls_data",
            "data": {"tool_call_id": tool_call_id, "tool_name": tool_name, "inputs": inputs},
        }
    }


@pytest.mark.unit
async def test_a_turn_records_its_calls_in_stream_order_as_the_tools_that_ran() -> None:
    raw = {
        "name": "execute",
        "args": {"tool_name": "GMAIL_SEND_EMAIL", "data": {"subject": "hi"}},
        "id": "own-1",
    }
    ctx = cast(SubagentExecutionContext, object())

    async def fake_run(given: object, *, stream_writer: Any) -> SubagentOutcome:
        assert given is ctx
        stream_writer(_card("own-1", "GMAIL_SEND_EMAIL", {}))
        stream_writer(_card("sub-1", "GMAIL_FETCH_MESSAGES", {"query": "x"}))
        stream_writer(_card("sub-1", "GMAIL_FETCH_MESSAGES", {"query": "x"}))
        stream_writer({"progress": "not a card"})
        listed = [{"summary": "Standup"}, {"summary": "Dentist"}]
        stream_writer({"tool_data": {"tool_name": "calendar_fetch_data", "data": listed}})
        return SubagentOutcome(text="sent")

    async def its_thread(given: object) -> list[AnyMessage]:
        assert given is ctx
        return [AIMessage(content="", tool_calls=[raw])]

    runner = "app.agents.core.subagents.subagent_runner"
    with (
        patch(f"{runner}.execute_subagent_stream", fake_run),
        patch(f"{runner}.thread_messages", its_thread),
    ):
        did = await capability._run_turn(ctx)

    assert did.calls == [
        {"name": "GMAIL_SEND_EMAIL", "args": {"subject": "hi"}},
        {"name": "GMAIL_FETCH_MESSAGES", "args": {"query": "x"}},
    ]
    assert did.text == "sent"
    assert did.shown == ["Standup", "Dentist"]
