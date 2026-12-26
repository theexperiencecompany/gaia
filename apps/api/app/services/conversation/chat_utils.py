from dataclasses import dataclass

from langchain_core.messages import AnyMessage, BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, ConfigDict

from app.agents.llm.chatbot import chatbot
from app.agents.prompts.convo_prompts import CONVERSATION_DESCRIPTION_GENERATOR
from app.constants.chat import UNTITLED_CONVERSATION
from app.constants.log_tags import LogTag
from app.models.message_models import MessageDict, SelectedWorkflowData
from app.models.user_models import AuthenticatedUser
from app.services.conversation_service import (
    update_conversation_description,
)
from app.utils.general_utils import clip_text
from app.utils.traced import traced
from shared.py.wide_events import log


class _TurnContent(BaseModel):
    """The ``content`` of one ``MessageDict`` history turn, read once."""

    model_config = ConfigDict(extra="ignore")

    content: str


class _ChatbotReply(BaseModel):
    """The {"messages": [...]} envelope chatbot returns, parsed once."""

    model_config = ConfigDict(extra="ignore")

    messages: list[BaseMessage]


@dataclass(slots=True, frozen=True)
class PromptResponse:
    """What do_prompt_no_stream returns: the model's reply text."""

    response: str


async def _generate_description_from_message(
    last_message: MessageDict | None,
    selected_tool: str | None,
    selected_workflow: SelectedWorkflowData | None,
    user_id: str,
) -> str:
    """Generate a conversation description from message context, metered to user_id."""
    user_message = (
        clip_text(_TurnContent.model_validate(last_message).content, 800)
        if last_message
        else "New conversation started"
    )

    workflow_context = f" - Workflow: {selected_workflow.title}" if selected_workflow else ""

    try:
        response = await do_prompt_no_stream(
            prompt=CONVERSATION_DESCRIPTION_GENERATOR.format(
                user_message=user_message,
                selectedTool=selected_tool,
                workflow_context=workflow_context,
            ),
            user_id=user_id,
        )

        return response.response.replace('"', "").strip()
    except Exception as e:
        log.error(
            f"{LogTag.CHAT} Failed to generate description",
            error=str(e),
            error_type=type(e).__name__,
        )
        return UNTITLED_CONVERSATION


@traced("Generate Conversation Description")
async def generate_and_update_description(
    conversation_id: str,
    last_message: MessageDict | None,
    user: AuthenticatedUser,
    selected_tool: str | None,
    selected_workflow: SelectedWorkflowData | None = None,
) -> str:
    """Generate a description for an existing conversation and update it."""
    description = await _generate_description_from_message(
        last_message, selected_tool, selected_workflow, user.user_id
    )

    try:
        await update_conversation_description(conversation_id, description, user)
    except Exception as e:
        log.error(
            f"{LogTag.CHAT} Failed to persist description to DB for",
            conversation_id=conversation_id,
            error=str(e),
            error_type=type(e).__name__,
        )

    return description


async def do_prompt_no_stream(
    prompt: str,
    *,
    user_id: str,
    system_prompt: str | None = None,
) -> PromptResponse:
    """Execute a single LLM prompt without streaming, metered to user_id; returns the AI's reply."""
    messages: list[AnyMessage] = [SystemMessage(content=system_prompt)] if system_prompt else []
    messages.append(HumanMessage(content=prompt))

    response = await chatbot(messages, user_id=user_id)

    # BaseMessage.text handles both plain-string and list-of-blocks content uniformly.
    ai_message = _ChatbotReply.model_validate(response).messages[0]
    return PromptResponse(response=ai_message.text)
