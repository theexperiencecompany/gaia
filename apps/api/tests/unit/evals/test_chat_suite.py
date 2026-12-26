"""The chat suite reads a turn's tool calls off the conversation log."""

from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from scripts.evals.core.providers import load_config
from scripts.evals.core.types import Case
from scripts.evals.suites import capability
from scripts.evals.suites.chat import ChatTransport, calls_in

from app.models.conversation_log_models import FailureReason, LoggedEntry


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


@pytest.mark.unit
async def test_a_reply_the_runtime_could_not_write_is_an_error_whatever_was_said() -> None:
    """Regression: a model outage was scored as the agent's answer, and could even pass."""
    failed = SimpleNamespace(
        text="Looking into", failure="x", settled=SimpleNamespace(failure=next(iter(FailureReason)))
    )
    ports = MagicMock()
    ports.log.read_after = AsyncMock(return_value=[])
    transport = ChatTransport(load_config())
    with (
        patch("app.services.conversation.runtime.runtime_ports", return_value=ports),
        patch("app.services.hil.preferences.update_hil_preferences", AsyncMock()),
        patch("app.utils.auth_utils.build_user_context"),
        patch.object(capability, "mint_paying_user", AsyncMock()),
        patch.object(capability, "_compute_end_state", AsyncMock(return_value={})),
        patch.object(transport, "_say", AsyncMock(return_value=failed)),
    ):
        run = await transport._run_case(Case("x", "t", "hi"), MagicMock(), MagicMock())

    assert run.error == next(iter(FailureReason)).value
