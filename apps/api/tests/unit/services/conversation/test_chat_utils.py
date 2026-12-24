"""Unit tests for chat_utils description generation and one-shot prompting."""

from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
import pytest

from app.models.agent_models import get_user_id
from app.models.message_models import MessageDict
from app.services.conversation.chat_utils import (
    _generate_description_from_message,
    do_prompt_no_stream,
)

USER_ID = "507f1f77bcf86cd799439011"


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
            last_message, selected_tool=None, selected_workflow=None, user_id=USER_ID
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
            last_message, selected_tool=None, selected_workflow=None, user_id=USER_ID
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
            selected_workflow=None,
            user_id=USER_ID,
        )

        assert get_user_id(mock_ainvoke.call_args.kwargs["config"]) == USER_ID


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
