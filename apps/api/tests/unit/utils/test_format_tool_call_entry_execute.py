"""format_tool_call_entry must render an execute-proxied call as its REAL tool.

Without the unwrap every proxied card in the "Used N tools" thread collapses to
a generic "Execute" row: wrong name, wrong category/icon, envelope as inputs.
"""

from datetime import UTC, datetime
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import ToolCall
import pytest

from app.agents.core.agent_utils import format_tool_call_entry

REGISTRY_PATCH = "app.agents.core.agent_utils.get_tool_registry"


def _registry(category: str = "GMAIL") -> MagicMock:
    registry = MagicMock()
    registry.get_category_of_tool.return_value = category
    registry.get_all_tools_for_search.return_value = []
    return registry


def _execute_call(**overrides: Any) -> dict[str, Any]:
    call: dict[str, Any] = {
        "name": "execute",
        "id": "tc-exec-1",
        "args": {
            "task_description": "Sending the reply to Bob",
            "tool_name": "GMAIL_SEND_EMAIL",
            "data": {"recipient_email": "bob@example.com", "subject": "Re: deck"},
        },
    }
    call.update(overrides)
    return call


@pytest.mark.unit
class TestExecuteProxyRendering:
    async def test_card_carries_the_real_tool_identity(self) -> None:
        with patch(REGISTRY_PATCH, new_callable=AsyncMock, return_value=_registry()):
            entry = await format_tool_call_entry(_execute_call())  # type: ignore[arg-type]  # hand-built dict stands in for a ToolCall
        assert entry is not None
        data = entry["data"]
        assert data["tool_name"] == "GMAIL_SEND_EMAIL"
        assert (data["tool_category"], data["integration_name"]) == ("gmail", "Gmail")
        assert data["inputs"] == {"recipient_email": "bob@example.com", "subject": "Re: deck"}

    async def test_a_connector_call_wears_the_connectors_own_name_and_logo(self) -> None:
        call = _execute_call(
            args={
                "task_description": "List your repositories",
                "tool_name": "run_connector",
                "data": {"connector_id": "github-cli", "argv": ["repo", "list"]},
            }
        )
        with patch(REGISTRY_PATCH, new_callable=AsyncMock, return_value=_registry("connectors")):
            entry = await format_tool_call_entry(cast(ToolCall, call))
        assert entry is not None
        data = entry["data"]
        assert (data["message"], data["finished_message"]) == (
            "Using GitHub CLI",
            "Used GitHub CLI",
        )
        assert data["integration_name"] == "GitHub CLI"
        assert "github.com" in data["icon_url"]

    async def test_the_account_a_call_acted_as_is_on_its_card(self) -> None:
        call = _execute_call()
        call["args"]["account"] = "work@example.com"
        with patch(REGISTRY_PATCH, new_callable=AsyncMock, return_value=_registry()):
            entry = await format_tool_call_entry(cast(ToolCall, call))
        assert entry is not None
        assert entry["data"]["inputs"] == {
            "recipient_email": "bob@example.com",
            "subject": "Re: deck",
            "account": "work@example.com",
        }

    async def test_task_description_is_the_display_label(self) -> None:
        with patch(REGISTRY_PATCH, new_callable=AsyncMock, return_value=_registry()):
            entry = await format_tool_call_entry(_execute_call())  # type: ignore[arg-type]  # hand-built dict stands in for a ToolCall
        assert entry is not None
        assert entry["data"]["message"] == "Sending the reply to Bob"
        assert entry["data"]["show_category"] is False

    async def test_missing_task_description_falls_back_to_humanized_name(self) -> None:
        call = _execute_call()
        del call["args"]["task_description"]
        with patch(REGISTRY_PATCH, new_callable=AsyncMock, return_value=_registry()):
            entry = await format_tool_call_entry(call)  # type: ignore[arg-type]  # hand-built dict stands in for a ToolCall
        assert entry is not None
        assert "Execute" not in entry["data"]["message"]
        assert entry["data"]["tool_name"] == "GMAIL_SEND_EMAIL"

    async def test_malformed_execute_renders_as_itself(self) -> None:
        call = _execute_call(args={"task_description": "d", "data": {}})
        with patch(REGISTRY_PATCH, new_callable=AsyncMock, return_value=_registry("execute")):
            entry = await format_tool_call_entry(call)  # type: ignore[arg-type]  # hand-built dict stands in for a ToolCall
        assert entry is not None
        assert entry["data"]["tool_name"] == "execute"

    async def test_direct_call_rendering_is_unchanged(self) -> None:
        call = {"name": "get_weather", "args": {"city": "Berlin"}, "id": "tc5"}
        with patch(REGISTRY_PATCH, new_callable=AsyncMock, return_value=_registry("weather")):
            entry = await format_tool_call_entry(call)  # type: ignore[arg-type]  # hand-built dict stands in for a ToolCall
        assert entry is not None
        assert entry["data"]["tool_name"] == "get_weather"
        assert entry["data"]["inputs"] == {"city": "Berlin"}


@pytest.mark.unit
class TestTicketCards:
    @pytest.mark.parametrize(
        ("ticket", "label"),
        [("approve", "Going ahead with what you approved"), ("revoke", "Withdrawing an approval")],
    )
    async def test_a_ticket_call_renders_as_an_approvals_card_with_its_own_label(
        self, ticket: str, label: str
    ) -> None:
        call = _execute_call()
        call["args"] = {
            "task_description": "Running the approved creation of run3 pair-A",
            "tool_name": ticket,
            "data": {"id": "t1"},
        }
        with patch(REGISTRY_PATCH, new_callable=AsyncMock, return_value=_registry("unknown")):
            entry = await format_tool_call_entry(cast(ToolCall, call))
        assert entry is not None
        data = entry["data"]
        assert (data["tool_name"], data["tool_category"], data["message"]) == (
            ticket,
            "approvals",
            label,
        )
        assert data["show_category"] is False


@pytest.mark.unit
class TestTheEntryEnvelope:
    async def test_the_entry_is_stamped_with_the_calls_category_and_when_it_rendered(self) -> None:
        call = {"name": "get_weather", "args": {"city": "Berlin"}, "id": "tc5"}
        before = datetime.now(UTC)
        with patch(REGISTRY_PATCH, new_callable=AsyncMock, return_value=_registry("weather")):
            entry = await format_tool_call_entry(cast(ToolCall, call))
        assert entry is not None
        assert entry["tool_category"] == entry["data"]["tool_category"] == "weather"
        assert before <= datetime.fromisoformat(entry["timestamp"]) <= datetime.now(UTC)

    async def test_a_call_with_no_known_category_is_stamped_with_an_empty_one(self) -> None:
        call = {"name": "get_weather", "args": {"city": "Berlin"}, "id": "tc5"}
        registry = _registry()
        registry.get_category_of_tool.return_value = None
        with patch(REGISTRY_PATCH, new_callable=AsyncMock, return_value=registry):
            entry = await format_tool_call_entry(cast(ToolCall, call))
        assert entry is not None
        assert entry["tool_category"] == entry["data"]["tool_category"] == ""


@pytest.mark.unit
class TestFinishedLabel:
    async def test_a_connector_call_names_how_it_reads_once_finished(self) -> None:
        call = {"name": "run_connector", "id": "tc-conn-1", "args": {"command": "gh issue list"}}
        with patch(REGISTRY_PATCH, new_callable=AsyncMock, return_value=_registry("connectors")):
            entry = await format_tool_call_entry(cast(ToolCall, call))
        assert entry is not None
        data = entry["data"]
        assert (data["message"], data["finished_message"]) == (
            "Running a connector command",
            "Ran a connector command",
        )

    async def test_a_tool_with_one_label_has_no_finished_label(self) -> None:
        call = {"name": "read", "id": "tc-read-2", "args": {}}
        with patch(REGISTRY_PATCH, new_callable=AsyncMock, return_value=_registry("coding")):
            entry = await format_tool_call_entry(cast(ToolCall, call))
        assert entry is not None
        assert "finished_message" not in entry["data"]


@pytest.mark.unit
class TestBashCallDescription:
    async def test_a_bash_card_carries_the_description_of_its_command(self) -> None:
        call = {
            "name": "bash",
            "id": "tc-bash-1",
            "args": {"command": "curl -X POST https://api.x.io/v1/a"},
        }
        with patch(REGISTRY_PATCH, new_callable=AsyncMock, return_value=_registry("coding")):
            entry = await format_tool_call_entry(cast(ToolCall, call))
        assert entry is not None
        data = entry["data"]
        assert (data["message"], data["finished_message"]) == ("api.x.io/v1/a", "api.x.io/v1/a")
        assert (data["program"], data["icon_program"]) == ("curl", "curl")
        assert data["http"] == {"method": "POST", "host": "api.x.io", "target": "api.x.io/v1/a"}

    async def test_another_tool_carries_no_bash_description(self) -> None:
        call = {"name": "read", "id": "tc-read-1", "args": {"command": "ls"}}
        with patch(REGISTRY_PATCH, new_callable=AsyncMock, return_value=_registry("coding")):
            entry = await format_tool_call_entry(cast(ToolCall, call))
        assert entry is not None
        assert "program" not in entry["data"]
        assert "http" not in entry["data"]
