from typing import cast

from langchain_core.messages import AnyMessage, BaseMessage

from app.agents.llm.client import ainvoke_llm, metered_config, resolve_model
from app.agents.llm.exceptions import CHATBOT_OPERATIONAL_EXCEPTIONS
from app.agents.llm.failure_fields import failed_call_fields
from app.constants.llm import ReasoningLevel
from app.constants.log_tags import LogTag
from shared.py.wide_events import log


async def chatbot(messages: list[AnyMessage], *, user_id: str) -> dict[str, list[BaseMessage]]:
    """Run a one-shot LLM call over a message list (no graph, no checkpointer).

    Always runs on the default model — one-shot helpers never use the pro
    model, metered to user_id. Operational failures are logged and re-raised;
    callers own how they degrade, not this helper.
    """
    try:
        response = cast(
            BaseMessage,
            await ainvoke_llm(
                resolve_model(reasoning=ReasoningLevel.OFF),
                messages,
                config=metered_config(user_id),
                label="chatbot",
            ),
        )
    except CHATBOT_OPERATIONAL_EXCEPTIONS as e:
        log.error(f"{LogTag.AGENT} chatbot LLM call failed", **failed_call_fields(e))
        raise
    return {"messages": [response]}
