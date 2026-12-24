"""Unit tests for chat_utils description generation and one-shot prompting."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
import pytest

from app.agents.prompts.convo_prompts import CONVERSATION_DESCRIPTION_GENERATOR
from app.models.agent_models import get_user_id
from app.models.message_models import MessageDict, SelectedWorkflowData
from app.services.conversation.chat_utils import (
    PromptResponse,
    _generate_description_from_message,
    do_prompt_no_stream,
    generate_and_update_description,
)
from tests.factories import make_authenticated_user
from tests.helpers import captured_wide_event, last_await

USER_ID = "507f1f77bcf86cd799439011"
_MOD = "app.services.conversation.chat_utils"


class TestGenerateDescriptionFromMessage:
    @pytest.mark.regression
    @patch("app.agents.llm.chatbot.log")
    @patch("app.agents.llm.chatbot.ainvoke_llm", new_callable=AsyncMock)
    async def test_falls_back_to_new_chat_when_llm_call_fails(
        self, mock_ainvoke: AsyncMock, mock_log: object
    ) -> None:
        # An operational LLM failure (provider outage, out-of-credits, ...) must
        # never surface as the conversation's title — chatbot() used to swallow
        # this and hand back a fake success message that got persisted verbatim.
        mock_ainvoke.side_effect = ConnectionError("provider down")
        last_message: MessageDict = {"role": "user", "content": "plan my week"}

        description = await _generate_description_from_message(
            last_message, selected_tool=None, user_id=USER_ID
        )

        assert description == "New Chat"

    @patch("app.agents.llm.chatbot.resolve_model")
    @patch("app.agents.llm.chatbot.ainvoke_llm", new_callable=AsyncMock)
    async def test_uses_llm_response_on_success(
        self, mock_ainvoke: AsyncMock, mock_get_default: MagicMock
    ) -> None:
        mock_get_default.return_value = MagicMock()
        mock_ainvoke.return_value = AIMessage(content='"Weekly planning"')
        last_message: MessageDict = {"role": "user", "content": "plan my week"}

        description = await _generate_description_from_message(
            last_message, selected_tool=None, user_id=USER_ID
        )

        assert description == "Weekly planning"

    @pytest.mark.regression
    @patch("app.agents.llm.chatbot.resolve_model")
    @patch("app.agents.llm.chatbot.ainvoke_llm", new_callable=AsyncMock)
    async def test_the_title_call_is_metered_to_the_user(
        self, mock_ainvoke: AsyncMock, mock_get_default: MagicMock
    ) -> None:
        """Regression: the title call ran with no config, so its spend reached the ledger as no one's."""
        mock_get_default.return_value = MagicMock()
        mock_ainvoke.return_value = AIMessage(content="Weekly planning")

        await _generate_description_from_message(
            {"role": "user", "content": "plan my week"},
            selected_tool=None,
            user_id=USER_ID,
        )

        assert get_user_id(mock_ainvoke.call_args.kwargs["config"]) == USER_ID

    @pytest.mark.parametrize(("title", "said"), [("Morning brief", True), (None, False)])
    async def test_the_prompt_names_the_workflow_only_when_there_is_one(
        self, title: str | None, said: bool
    ) -> None:
        workflow = (
            SelectedWorkflowData(id="w1", title=title, description="", steps=[]) if title else None
        )
        with patch(
            "app.services.conversation.chat_utils.do_prompt_no_stream",
            new_callable=AsyncMock,
            return_value=PromptResponse(response="A title"),
        ) as ask:
            await _generate_description_from_message(
                {"role": "user", "content": "go"},
                selected_tool=None,
                selected_workflow=workflow,
                user_id=USER_ID,
            )

        expected = CONVERSATION_DESCRIPTION_GENERATOR.format(
            user_message="go",
            selected_tool=None,
            workflow_context=" - Workflow: Morning brief" if said else "",
        )
        assert last_await(ask).kwargs["prompt"] == expected


SAID: MessageDict = {"role": "user", "content": "plan my week"}


class TestAConversationsTitle:
    async def _write(self, said: MessageDict | None, tool: str | None, user_id: str) -> str:
        assert (said, tool, user_id) == (SAID, "calendar", USER_ID)
        return "My week"

    @pytest.fixture
    def titled(self) -> Iterator[AsyncMock]:
        with (
            patch(f"{_MOD}._generate_description_from_message", self._write),
            patch(f"{_MOD}.update_conversation_description", AsyncMock()) as titled,
        ):
            yield titled

    async def test_the_conversation_keeps_the_title_written_for_it(self, titled: AsyncMock) -> None:
        user = make_authenticated_user(user_id=USER_ID)

        title = await generate_and_update_description("conv-1", SAID, user, "calendar")

        assert title == "My week"
        titled.assert_awaited_once_with("conv-1", "My week", user)

    async def test_a_title_that_could_not_be_kept_is_still_shown_and_said_to_have_failed(
        self, titled: AsyncMock
    ) -> None:
        titled.side_effect = ConnectionError("postgres down")

        async with captured_wide_event() as event:
            title = await generate_and_update_description(
                "conv-1", SAID, make_authenticated_user(user_id=USER_ID), "calendar"
            )

        assert title == "My week"
        [failure] = event["errors"]
        assert (failure["conversation_id"], failure["error_type"]) == ("conv-1", "ConnectionError")


class TestDoPromptNoStream:
    @patch("app.agents.llm.chatbot.resolve_model")
    @patch("app.agents.llm.chatbot.ainvoke_llm", new_callable=AsyncMock)
    async def test_sends_the_system_prompt_then_the_prompt(
        self, mock_ainvoke: AsyncMock, mock_get_default: MagicMock
    ) -> None:
        mock_get_default.return_value = MagicMock()
        mock_ainvoke.return_value = AIMessage(content="done")

        reply = await do_prompt_no_stream(
            prompt="refine this", user_id=USER_ID, system_prompt="brief"
        )

        assert reply.response == "done"
        assert mock_ainvoke.call_args.args[1] == [
            SystemMessage(content="brief"),
            HumanMessage(content="refine this"),
        ]

    @patch("app.agents.llm.chatbot.resolve_model")
    @patch("app.agents.llm.chatbot.ainvoke_llm", new_callable=AsyncMock)
    async def test_propagates_operational_llm_failures(
        self, mock_ainvoke: AsyncMock, mock_get_default: MagicMock
    ) -> None:
        # Callers (e.g. image prompt refinement) must see the failure, not a
        # fabricated "successful" response they'd silently treat as real output.
        mock_get_default.return_value = MagicMock()
        mock_ainvoke.side_effect = ConnectionError("provider down")

        with pytest.raises(ConnectionError, match="provider down"):
            await do_prompt_no_stream(prompt="refine this", user_id=USER_ID)
