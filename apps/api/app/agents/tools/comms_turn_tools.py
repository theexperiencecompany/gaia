"""How comms says which of the user's messages it dealt with, and ends a turn not worth a message.

Each is a tool call, so the choice arrives as arguments its schema validated, never inside
reply text. Every one names the messages it closes by their [#n] handle; a message stays open
until one does. The comms graph ends the turn after a step whose calls are all of these
(turn_ending), so no model call follows.
"""

from collections.abc import Sequence
from typing import Annotated

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolCall
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import ToolException, tool
from langgraph.prebuilt import InjectedState
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from app.agents.core.comms_ledger import Closing, attach_files, close, keep_silent
from app.agents.llm.multimodal import extract_text_content
from app.constants.chat import ConversationSource
from app.constants.comms import ANSWERED_TOOL_NAME, REACT_TOOL_NAME, STAY_SILENT_TOOL_NAME
from app.constants.conversation import LOG_SEQ
from app.constants.general import CALL_EXECUTOR_NAME
from app.constants.reactions import (
    EMOJI_PRESENTATION_SELECTOR,
    OFFENSIVE_REACTION_EMOJI,
    REACTION_PALETTE_BY_SURFACE,
)
from app.models.agent_config import read_agent_configurable
from shared.py.analytics.catalog.properties import Emoji

_HANDLES = "[#n] message handles as ints."
_ATTACH = "Output file paths to send (empty sends none)."


class AnsweredArgs(BaseModel):
    message_ids: list[int] | None = Field(default=None, description=_HANDLES)
    attach: list[str] | None = Field(default=None, description=_ATTACH)

    @model_validator(mode="after")
    def _names_or_attaches(self) -> "AnsweredArgs":
        if not self.message_ids and not self.attach:
            raise ValueError("name the messages answered, attach files, or both")
        return self


class ReactArgs(BaseModel):
    emoji: Emoji = Field(description="One emoji only.")
    message_id: int = Field(description="[#n] handle to react to.")


class StaySilentArgs(BaseModel):
    reason: str = Field(description="Log-only reason.")
    message_ids: list[int] = Field(
        default_factory=list,
        description=f"{_HANDLES} Empty if none open.",
    )


class HandedOffArgs(BaseModel):
    model_config = ConfigDict(extra="ignore")

    task: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    for_messages: list[int] | None = None
    acceptance_criteria: list[str] | None = None
    desired_outcome: str | None = None
    time_horizon: str = "one_shot"
    ack: str = ""


def reaction_refusal(emoji: str, config: RunnableConfig) -> str | None:
    """Return why emoji cannot be this run's reaction, for the model to pick again; None when it can."""
    if emoji in OFFENSIVE_REACTION_EMOJI:
        return f"{emoji} is not a reaction GAIA uses. Pick another emoji, or reply in words."
    surface = ConversationSource.coerce(read_agent_configurable(config).conversation_source)
    if surface is None:
        return None
    allowed = REACTION_PALETTE_BY_SURFACE.get(surface)
    if allowed is None or emoji.replace(EMOJI_PRESENTATION_SELECTOR, "") in allowed:
        return None
    return (
        f"{surface.display_name} does not accept {emoji} as a reaction. "
        f"Pick exactly one of: {' '.join(allowed)}"
    )


@tool(ANSWERED_TOOL_NAME)
async def answered(
    config: RunnableConfig,
    messages: Annotated[list[AnyMessage], InjectedState("messages")],
    message_ids: Annotated[list[int] | None, _HANDLES] = None,
    attach: Annotated[list[str] | None, _ATTACH] = None,
) -> str:
    """Mark open msg(s) answered (2+ open; write reply first) and/or attach output file paths."""
    if not message_ids and not attach:
        raise ToolException("Name the messages you answered, attach files, or both.")
    if message_ids:
        unworded = unanswered_in_words(messages, message_ids)
        if unworded:
            raise ToolException(
                f"Nothing you wrote answers {', '.join(f'#{seq}' for seq in unworded)} yet. "
                "Write the answer in your reply, then name it."
            )
        close(config, Closing.ANSWERED, message_ids)
    if attach:
        attach_files(config, attach)
    return "Noted."


def unanswered_in_words(messages: Sequence[AnyMessage], seqs: Sequence[int]) -> list[int]:
    """Return the seqs no reply text written after that message could answer."""
    arrived = {
        seq: index
        for index, message in enumerate(messages)
        if isinstance(message, HumanMessage)
        and isinstance(seq := message.additional_kwargs.get(LOG_SEQ), int)
    }
    worded = [
        index
        for index, message in enumerate(messages)
        if isinstance(message, AIMessage) and extract_text_content(message.content).strip()
    ]
    since = {seq: arrived.get(seq, len(messages)) for seq in seqs}
    # `>=` reads the same: a reply's index is never a user message's, nor len(messages).
    return [seq for seq in seqs if not any(i > since[seq] for i in worded)]  # pragma: no mutate


@tool(REACT_TOOL_NAME, args_schema=ReactArgs)
async def react(emoji: str, message_id: int, config: RunnableConfig) -> str:
    """React to one message with an emoji (ends turn; write no text)."""
    refusal = reaction_refusal(emoji, config)
    if refusal is not None:
        return refusal
    close(config, Closing.REACTED, [message_id], emoji)
    return f"Reacted {emoji}."


@tool(STAY_SILENT_TOOL_NAME, args_schema=StaySilentArgs)
async def stay_silent(
    reason: str, config: RunnableConfig, message_ids: list[int] | None = None
) -> str:
    """Stay silent on background/no-op updates (ends turn; write no text)."""
    del reason
    if message_ids:
        close(config, Closing.SILENT, message_ids)
    keep_silent(config)
    return "Sent nothing."


# A refusal (a message not open, a reply with no words) is the model's to correct: a result, not a raise.
for _closer in (answered, react, stay_silent):
    _closer.handle_tool_error = True


_ENDINGS: dict[str, type[AnsweredArgs | ReactArgs | StaySilentArgs | HandedOffArgs]] = {
    ANSWERED_TOOL_NAME: AnsweredArgs,
    REACT_TOOL_NAME: ReactArgs,
    STAY_SILENT_TOOL_NAME: StaySilentArgs,
    CALL_EXECUTOR_NAME: HandedOffArgs,
}


def turn_ending(
    message: AIMessage, config: RunnableConfig
) -> AnsweredArgs | ReactArgs | StaySilentArgs | HandedOffArgs | None:
    """Return how a model message ends the turn; None when it calls work, or calls nothing.

    Only a message whose every call is a turn ending, each valid by its schema and a reaction
    the run's surface accepts, ends the turn: an invalid one goes back to the model as a failed call.
    A reaction or silence wins over answered or hand-off when a step makes both: it decides the outcome.
    """
    calls: list[ToolCall] = message.tool_calls
    if not calls or any(call["name"] not in _ENDINGS for call in calls):
        return None
    try:
        endings = [_ENDINGS[call["name"]].model_validate(call["args"]) for call in calls]
    except ValidationError:
        return None
    if any(
        isinstance(ending, ReactArgs) and reaction_refusal(ending.emoji, config)
        for ending in endings
    ):
        return None
    wordless = [ending for ending in endings if isinstance(ending, ReactArgs | StaySilentArgs)]
    return wordless[0] if wordless else endings[0]
