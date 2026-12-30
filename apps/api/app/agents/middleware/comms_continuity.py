"""Selective reasoning middleware for deep multi-turn Comms threads.

Everyday 1-3 turn chats stay on Comms' default zero-reasoning lane for instant
TTFT and minimal cost. Once an interactive, non-voice conversation accumulates
multiple prior user turns, Comms stays on gpt-5.6-luna with medium reasoning
and an ephemeral pre-turn continuity check placed right before the latest user
message, preserving full cross-user and prior-turn prompt caching.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Final, cast, override

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ModelRequest, ModelResponse
from langchain_core.language_models import BaseChatModel, LanguageModelLike
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool

from app.agents.context.slots import PRESENCE_NOTE_MARKER, PromptSlot, has_marker, slot_of
from app.agents.llm.client import LLMInvokeOptions, ainvoke_llm
from app.agents.llm.lane import ModelLane
from app.agents.llm.multimodal import extract_text_content
from app.agents.llm.wire import ModelRunnable, bind_sticky_session
from app.config.settings import settings
from app.constants.chat import ConversationSource
from app.constants.general import COMMS_AGENT_NAME
from app.constants.llm import (
    AGENT_REASONING,
    COMMS_MODEL_NAME,
    LANE_FIELD_ID,
    LLMProviderName,
    OpenRouterReasoning,
)
from app.models.agent_config import StepTurnRef
from app.models.agent_models import (
    AgentConfigurable,
    agent_configurable,
    current_run_config,
)
from app.services.conversation.comms_input import SYSTEM_EVENT_NOTE_MARKER
from shared.py.wide_events import log

ModelCallHandler = Callable[[ModelRequest], Awaitable[ModelResponse]]

#: Minimum user turns (including the current turn) before enabling multi-turn continuity mode.
#: Leaves 1-3 turn everyday chats completely untouched.
COMMS_CONTINUITY_MIN_USER_TURNS: Final[int] = 4

#: Ephemeral pre-turn checklist injected only on deep multi-turn threads right before the
#: latest user message so the static prompt and all prior turns remain 100% cache-intact.
COMMS_CONTINUITY_NOTE: Final[str] = (
    "[Multi-turn continuity check before replying]\n"
    "1. Silently review Turn 1 through the latest turn for ANY earlier user detail connected to "
    "this message (even if the topic drifted in between): named people, projects/plants/pets/items, "
    "interests or fascinations, diets, allergies, tastes, dislikes, locations, budgets, and "
    "min/max/distance/word/char/format/banned-word limits. Reference and tailor your reply "
    "explicitly to ALL relevant earlier details, and never suggest options that violate a user's "
    "stated constraint or minimum/maximum bound.\n"
    "2. Review EVERY prior assistant turn for exact numbers, timings, definitions, or "
    "recommendations overlapping this message. Restate the exact earlier specifics verbatim "
    "rather than paraphrasing loosely, gently flag any conflict with the user's new plan instead "
    "of agreeing, honor the user's stated scenario date in hypotheticals, and stand by verified "
    "accurate earlier answers on pushback rather than walking them back.\n"
    "3. When editing, adjusting, or reverting a chat draft, post, or schedule: output the "
    "complete updated version directly using base-then-patch (never paraphrase from memory). "
    "Identify the exact base turn (latest draft on edits; for reverts like 'turn N' or "
    "'before X', count user turns 1, 2, 3... ignoring [#n] log ids, and discard any wrapper or "
    "format introduced AFTER that turn). Start verbatim from that base text and apply only the "
    "requested deltas, preserving every unchanged word, qualifier/modifier (such as 'first'), "
    "exact date, punctuation, and requirement from that turn's prompt. When converting markdown "
    "formatting to plain-text emphasis, convert EVERY bold/italic span including inline words "
    "inside sentences (not just headings) to ALL CAPS while keeping original punctuation. When a "
    "fixed event time moves, recompute every dependent downstream slot (transit, airport "
    "check-in/boarding, meals, and user-stated delay buffers) to preserve realistic real-world "
    "gaps instead of keeping a physically broken time as 'tight'. When a target word count N is "
    "requested, expand or trim cleanly to land close to N words (at or slightly above N, within "
    "about 10 percent)."
)


@dataclass(frozen=True)
class ContinuityEligibility:
    """Decision record for whether a Comms model call enables deep multi-turn continuity mode."""

    eligible: bool
    reason: str
    user_turns: int = 0
    lane: ModelLane | None = None


def _is_real_user_message(msg: AnyMessage) -> bool:
    if not isinstance(msg, HumanMessage):
        return False
    if slot_of(msg) is PromptSlot.TIME or has_marker(msg, PRESENCE_NOTE_MARKER):
        return False
    if msg.additional_kwargs.get(SYSTEM_EVENT_NOTE_MARKER):
        return False
    return bool(extract_text_content(msg.content).strip())


def count_user_turns(messages: Sequence[AnyMessage]) -> int:
    """Count real user messages in messages, excluding system notes, clock notes, and presence notes."""
    return sum(1 for msg in messages if _is_real_user_message(msg))


def _with_continuity_note(messages: Sequence[AnyMessage]) -> list[AnyMessage]:
    """Return messages with COMMS_CONTINUITY_NOTE inserted right before the last real user message."""
    out = list(messages)
    note = SystemMessage(content=COMMS_CONTINUITY_NOTE)
    for idx in range(len(out) - 1, -1, -1):
        if _is_real_user_message(out[idx]):
            out.insert(idx, note)
            return out
    out.append(note)
    return out


def _context_disqualifier(
    configurable: AgentConfigurable, *, enabled: bool
) -> tuple[str | None, ModelLane | None]:
    if not enabled:
        return "disabled", None
    if settings.GAIA_SIM_MODE:
        return "sim_mode", None
    lane = ModelLane.from_configurable(configurable.get(LANE_FIELD_ID))
    if (
        lane is None
        or lane.provider is not LLMProviderName.OPENAI
        or lane.model != COMMS_MODEL_NAME
        or lane.reasoning is not None
    ):
        return "ineligible_lane", None
    source = ConversationSource.coerce(configurable.get("conversation_source"))
    if source is ConversationSource.VOICE:
        return "voice_channel", None
    step: StepTurnRef | None = configurable.get("conversation_step")
    if isinstance(step, Mapping) and step.get("asked") is False:
        return "not_user_asked", None
    for key, reason in (
        ("winding_down", "winding_down"),
        ("reports_automation", "reports_automation"),
        ("connected_app_grant_id", "connected_app"),
    ):
        if configurable.get(key):
            return reason, None
    return None, lane


def continuity_eligibility(
    messages: Sequence[AnyMessage],
    configurable: AgentConfigurable,
    *,
    enabled: bool = True,
    min_user_turns: int = COMMS_CONTINUITY_MIN_USER_TURNS,
) -> ContinuityEligibility:
    """Decide whether a Comms model call should enable multi-turn continuity reasoning."""
    reason, lane = _context_disqualifier(configurable, enabled=enabled)
    if reason is not None or lane is None:
        return ContinuityEligibility(False, reason or "ineligible_lane")
    turns = count_user_turns(messages)
    if turns < min_user_turns:
        return ContinuityEligibility(False, "below_turn_threshold", user_turns=turns)
    return ContinuityEligibility(True, "eligible", user_turns=turns, lane=lane)


def _rebound_config(config: RunnableConfig, lane: ModelLane) -> RunnableConfig:
    """Return a non-mutating copy of config rebound onto lane."""
    raw = dict(config.get("configurable") or {})
    rebound = {**lane.rebind(raw), LANE_FIELD_ID: lane.to_configurable()}
    return {**config, "configurable": rebound}


def _sticky_key(configurable: AgentConfigurable) -> str | None:
    session_id = configurable.get("session_id")
    if not session_id:
        return None
    return f"{session_id}-{COMMS_AGENT_NAME}"


def _bind_tools_and_session(
    chat_llm: LanguageModelLike,
    configurable: Mapping[str, object],
    tools: Sequence[BaseTool | dict[str, object]],
    sticky_key: str | None,
) -> ModelRunnable:
    model = cast(BaseChatModel, chat_llm.with_config(configurable=dict(configurable)))
    runnable: ModelRunnable = model.bind_tools(list(tools)) if tools else model
    return bind_sticky_session(runnable, sticky_key)


class CommsContinuityMiddleware(AgentMiddleware):
    """Enable medium reasoning and an ephemeral continuity check on deep multi-turn Comms threads.

    Sits innermost in the comms model-call middleware chain (after CommsNarratorMiddleware)
    so Turn-2 narrations stay on the slim narrator while budget walls and empty-completion
    retries still wrap every call.
    """

    def __init__(
        self,
        chat_llm: LanguageModelLike,
        *,
        enabled: bool = True,
        min_user_turns: int = COMMS_CONTINUITY_MIN_USER_TURNS,
    ) -> None:
        super().__init__()
        self._chat_llm = chat_llm
        self._enabled = enabled
        self._min_user_turns = min_user_turns

    @override
    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: ModelCallHandler,
    ) -> ModelResponse:
        config = current_run_config()
        configurable: AgentConfigurable = agent_configurable(config)
        decision = continuity_eligibility(
            request.messages,
            configurable,
            enabled=self._enabled,
            min_user_turns=self._min_user_turns,
        )
        if not decision.eligible or decision.lane is None:
            return await handler(request)

        elevated_lane = replace(decision.lane, reasoning=AGENT_REASONING)
        elevated_cfg: RunnableConfig = _rebound_config(config, elevated_lane)
        elevated_configurable = dict(elevated_cfg.get("configurable") or {})
        sticky_key = _sticky_key(configurable)
        primary = _bind_tools_and_session(
            self._chat_llm, elevated_configurable, request.tools, sticky_key
        )

        fallback_lane = elevated_lane.fallback()
        fallback_factory: Callable[[], ModelRunnable] | None = None
        fallback_cfg: RunnableConfig | None = None
        if fallback_lane is not None:
            fallback_cfg = _rebound_config(config, fallback_lane)
            fb_configurable = dict(fallback_cfg.get("configurable") or {})

            def _build_fallback() -> ModelRunnable:
                return _bind_tools_and_session(
                    self._chat_llm, fb_configurable, request.tools, sticky_key
                )

            fallback_factory = _build_fallback

        base_messages: list[AnyMessage] = []
        if request.system_message is not None:
            base_messages.append(request.system_message)
        base_messages.extend(request.messages)
        messages = _with_continuity_note(base_messages)

        reasoning: OpenRouterReasoning = AGENT_REASONING
        log.set_ns(
            "comms_continuity",
            model=COMMS_MODEL_NAME,
            reasoning_effort=reasoning["effort"],
            user_turns=decision.user_turns,
        )
        reply = cast(
            AIMessage,
            await ainvoke_llm(
                primary,
                messages,
                fallback=fallback_factory,
                config=elevated_cfg,
                label=COMMS_AGENT_NAME,
                options=LLMInvokeOptions(
                    meter_auxiliary=False,
                    fallback_config=fallback_cfg,
                    fallback_model=fallback_lane.model if fallback_lane else None,
                    sticky_session_id=sticky_key,
                ),
            ),
        )
        return ModelResponse(result=[reply])
