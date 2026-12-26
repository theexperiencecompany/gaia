"""The chat suite reads a turn's tool calls off the conversation log."""

from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from scripts.evals.core.providers import load_config
from scripts.evals.core.types import Case
from scripts.evals.suites import capability
from scripts.evals.suites.chat import ChatSuite, ChatTransport, calls_in, said_in

from app.models.conversation_log_models import FailureReason, LoggedEntry, Reply
from tests.unit.services.conversation.log_helpers import logged, settled, user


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
    ports.log.read_after = AsyncMock(return_value=[logged(1, user("u1"))])
    transport = ChatTransport(load_config())
    with (
        patch("app.services.conversation.runtime.runtime_ports", return_value=ports),
        patch("app.services.hil.preferences.update_hil_preferences", AsyncMock()),
        patch("app.utils.auth_utils.build_user_context"),
        patch("app.memory.chat_index.index_chat", AsyncMock()),
        patch.object(capability, "mint_paying_user", AsyncMock()),
        patch.object(capability, "_compute_end_state", AsyncMock(return_value={})),
        patch.object(transport, "_say", AsyncMock(return_value=failed)),
    ):
        run = await transport._run_case(Case("x", "t", "hi"), MagicMock(), MagicMock())

    assert run.error == next(iter(FailureReason)).value


@pytest.mark.unit
def test_an_answer_is_every_bubble_of_its_turn() -> None:
    """Regression: only the last bubble was read, so a two-part answer scored as half an answer."""
    entries = [
        user("u1"),
        Reply(id="o1", reply_id="r1", attempt_id="1.1"),
        Reply(id="o2", reply_id="r2", attempt_id="1.1/1", text="Lisbon, and it will be cold."),
        settled("s1", ["u1"], 1),
        Reply(id="o3", reply_id="r3", attempt_id="1.2", text="Added the jacket."),
        user("u2"),
    ]
    assert said_in(logged(seq, entry) for seq, entry in enumerate(entries, start=1)) == [
        "Lisbon, and it will be cold.\n\nAdded the jacket.",
        "",
    ]


@pytest.mark.unit
async def test_an_earlier_chat_is_searchable_before_the_question_is_asked() -> None:
    """Regression: asked within a second of the chat it was about, GAIA could not have found it."""
    done: list[str] = []
    said = SimpleNamespace(text="", failure=None, settled=None)
    ports = MagicMock()
    ports.log.read_after = AsyncMock(return_value=[logged(1, user("u1"))])

    async def say(_user: object, _conversation_id: str, text: str) -> object:
        done.append(text)
        return said

    async def index(_conversation_id: str, _user_id: str) -> int:
        done.append("indexed")
        return 1

    transport = ChatTransport(load_config())
    case = Case("x", "t", "who was at lunch?", setup={"earlier_chat": ["lunch with Nadia"]})
    with (
        patch("app.services.conversation.runtime.runtime_ports", return_value=ports),
        patch("app.services.hil.preferences.update_hil_preferences", AsyncMock()),
        patch("app.utils.auth_utils.build_user_context"),
        patch("app.memory.chat_index.index_chat", index),
        patch.object(capability, "mint_paying_user", AsyncMock()),
        patch.object(capability, "_compute_end_state", AsyncMock(return_value={})),
        patch.object(transport, "_say", say),
    ):
        await transport._run_case(case, MagicMock(), MagicMock())

    assert done == ["lunch with Nadia", "indexed", "who was at lunch?"]


@pytest.mark.unit
def test_a_case_that_needs_a_chat_is_only_asked_in_one() -> None:
    def tagged(suite: capability.CapabilitySuite) -> list[str]:
        return [case.id for case in suite.load_cases(load_config()) if "chat" in case.tags]

    assert tagged(capability.CapabilitySuite(load_config())) == []
    assert "find-told-in-chat" in tagged(ChatSuite(load_config()))


@pytest.mark.unit
def test_a_case_that_expects_a_notification_is_not_asked_in_a_chat() -> None:
    cases = ChatSuite(load_config()).load_cases(load_config())
    assert cases
    assert not [
        case.id for case in cases if "notifications" in (case.expected.get("end_state") or {})
    ]
