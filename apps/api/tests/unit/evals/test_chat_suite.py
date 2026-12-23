"""The chat suite reads a turn's tool calls off the conversation log."""

from types import SimpleNamespace
from typing import cast

import pytest
from scripts.evals.suites.chat import calls_in

from app.models.conversation_log_models import LoggedEntry


def _logged(*cards: dict[str, object]) -> LoggedEntry:
    return cast(LoggedEntry, SimpleNamespace(entry=SimpleNamespace(tool_data=cards)))


def _card(call_id: str, name: str) -> dict[str, object]:
    return {
        "tool_name": "tool_calls_data",
        "data": {"tool_call_id": call_id, "tool_name": name, "inputs": {"q": name}},
    }


@pytest.mark.unit
def test_calls_are_read_once_each_in_order_and_other_cards_are_not_calls() -> None:
    entries = [
        _logged(_card("1", "call_executor"), {"tool_name": "email_draft", "data": {}}),
        _logged(_card("2", "GMAIL_FETCH_THREAD"), _card("1", "call_executor")),
        cast(LoggedEntry, SimpleNamespace(entry=SimpleNamespace())),
    ]

    assert calls_in(entries) == [
        {"name": "call_executor", "args": {"q": "call_executor"}},
        {"name": "GMAIL_FETCH_THREAD", "args": {"q": "GMAIL_FETCH_THREAD"}},
    ]
