"""Unit tests for 4.1: Turn-2 Cheap Comms Narrator + Zero-LLM Simple Confirmations."""

from __future__ import annotations

from collections.abc import Sequence
import json
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

from langchain.agents.middleware.types import AgentState, ModelRequest, ModelResponse
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.runnables import Runnable, RunnableConfig
from pydantic import Field, SecretStr
import pytest
import tiktoken

from app.agents.context.slots import (
    DYNAMIC_CONTEXT_MARKER,
    MEMORY_RECALL_MARKER,
    PRESENCE_NOTE_MARKER,
    TIME_CONTEXT_MARKER,
    mark,
)
from app.agents.core.comms_ledger import close_ledger, open_ledger
from app.agents.llm.lane import ModelLane
from app.agents.llm.openai_direct import ChatOpenAIDirect
from app.agents.middleware.accounting import LLMAccountingMiddleware
from app.agents.middleware.comms_narrator import (
    COMMS_NARRATOR_MAX_REPORT_CHARS,
    COMMS_NARRATOR_MIN_CACHE_TOKENS,
    COMMS_NARRATOR_MODEL_NAME,
    COMMS_NARRATOR_STATIC_PROMPT,
    CommsNarratorMiddleware,
    NarratorEligibility,
    _match_fast_confirmation,
    build_narrator_messages,
    narrator_eligibility,
)
from app.agents.middleware.empty_completion import EmptyCompletionRetryMiddleware
from app.agents.prompts.comms_prompts import (
    BANNED_LITERALS_LINE_PREFIX,
    GAIA_PERSONA,
    GAIA_VOICE,
    PLATFORM_DELIVERY_NOTE,
    WHAT_WAS_MADE,
    outcome_delivery_note,
    tracked_todo_delivery_note,
)
from app.agents.prompts.user_instructions_prompts import render_user_instructions
from app.constants.agents import OutcomeState
from app.constants.chat import EMPTY_COMPLETION_RETRY_NOTICE, ConversationSource
from app.constants.conversation import (
    DECIDED_APPROVALS_NOTE,
    STILL_OPEN_NOTE,
    UNTOLD_RESULT_NOTE,
    WORK_CARDS_NOTE,
    WORK_DONE_NOTE,
    WORK_FILES_NOTE,
    WORK_UNFINISHED_NOTE,
)
from app.constants.general import COMMS_AGENT_NAME
from app.constants.llm import (
    COMMS_MODEL_NAME,
    COMMS_REASONING_EFFORT,
    DEFAULT_LLM_TEMPERATURE,
    FINISH_BESIDE_RETURNED,
    LANE_FIELD_ID,
    OPENAI_AGENT_MODEL_NAME,
    OPENAI_MAX_OUTPUT_TOKENS,
    LLMProviderName,
)
from app.models.agent_models import AgentConfigurable
from app.services.conversation.comms_input import SYSTEM_EVENT_NOTE_MARKER
from shared.py.conversation_wire import NEW_MESSAGE_BREAKER
from tests.helpers import BindableToolsFakeModel

_DEFAULT_OPENAI_COMMS_LANE = ModelLane(
    provider=LLMProviderName.OPENAI,
    model=COMMS_MODEL_NAME,
    reasoning=None,
    provider_pin=None,
)


def _turn2_configurable(**overrides: Any) -> AgentConfigurable:
    base: dict[str, Any] = {
        "thread_id": "conv-1",
        "conversation_id": "conv-1",
        "user_id": "64b7f0c2a1d3e4f5a6b7c8d9",
        "user_name": "Ada",
        "user_timezone": "America/New_York",
        "conversation_source": ConversationSource.WEB.value,
        LANE_FIELD_ID: _DEFAULT_OPENAI_COMMS_LANE.to_configurable(),
        "provider": LLMProviderName.OPENAI.value,
        "model": COMMS_MODEL_NAME,
        "conversation_step": {
            "epoch": 1,
            "batch_start": 3,
            "cause_through": 3,
            "answers": [],
            "asked": False,
        },
    }
    base.update(overrides)
    return cast(AgentConfigurable, base)


def _run_cfg(**overrides: Any) -> RunnableConfig:
    return {"configurable": dict(_turn2_configurable(**overrides))}


def _work_done_msg(report: str) -> HumanMessage:
    return HumanMessage(
        content=WORK_DONE_NOTE.format(report=report),
        additional_kwargs={SYSTEM_EVENT_NOTE_MARKER: True, "log_seq": 3},
    )


def _turn2_messages(
    *,
    user_ask: str = "Check my inbox for anything urgent",
    report: str = (
        "Found 1 urgent email from Maya Lin <maya@leaseco.com>: Lease renewal due Friday."
        + outcome_delivery_note(OutcomeState.DONE, None)
    ),
    dynamic_stable: str = "User Name: Ada\nUser Timezone: America/New_York",
    extra_trailing: list[AnyMessage] | None = None,
) -> list[AnyMessage]:
    return [
        SystemMessage(content="Huge Turn-1 static comms prompt " * 50),
        mark(SystemMessage(content=dynamic_stable), DYNAMIC_CONTEXT_MARKER),
        mark(SystemMessage(content="Core memory block that narrator skips."), MEMORY_RECALL_MARKER),
        HumanMessage(content=f"[#1] {user_ask}", additional_kwargs={"log_seq": 1}),
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "call_executor",
                    "args": {"task": "handle ask", "ack": "On it."},
                    "id": "call_1",
                }
            ],
        ),
        ToolMessage(
            content="Handed to the executor (task_id: task-1).",
            tool_call_id="call_1",
            name="call_executor",
        ),
        mark(SystemMessage(content="Voice reminder."), MEMORY_RECALL_MARKER),
        _work_done_msg(report),
        *(extra_trailing or []),
        mark(HumanMessage(content="[Current time: 2026-12-28 10:00 EST]"), TIME_CONTEXT_MARKER),
    ]


class _RecordingConfigurableModel(BindableToolsFakeModel):
    """Captures every with_config configurable and message list sent to it."""

    captured_configs: list[dict[str, object]] = Field(default_factory=list)
    captured_messages: list[list[BaseMessage]] = Field(default_factory=list)

    def with_config(
        self, config: RunnableConfig | None = None, **kwargs: Any
    ) -> Runnable[Any, AIMessage]:
        self.captured_configs.append(dict(kwargs.get("configurable") or {}))
        return self

    def _generate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> Any:
        self.captured_messages.append(list(messages))
        return super()._generate(messages, *args, **kwargs)

    async def _agenerate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> Any:
        return self._generate(messages, *args, **kwargs)


def _model_request(
    messages: Sequence[AnyMessage], model: BaseChatModel | None = None
) -> ModelRequest:
    msg_list = list(messages)
    return ModelRequest(
        model=model or _RecordingConfigurableModel(responses=[AIMessage(content="ok")]),
        messages=msg_list,
        tools=[],
        state={"messages": msg_list},
        runtime=MagicMock(),
    )


# ---------------------------------------------------------------------------
# 1. Static Prompt Cache Physics & Hygiene
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_static_narrator_prompt_clears_openai_cache_threshold_and_reuses_canonical_voice() -> None:
    enc = tiktoken.get_encoding("o200k_base")
    token_count = len(enc.encode(COMMS_NARRATOR_STATIC_PROMPT))
    assert token_count >= COMMS_NARRATOR_MIN_CACHE_TOKENS, (
        f"Static narrator prompt is {token_count} tokens; must be >= {COMMS_NARRATOR_MIN_CACHE_TOKENS} "
        "to guarantee OpenAI's 1,024-token cross-user prompt cache activates."
    )
    assert GAIA_PERSONA in COMMS_NARRATOR_STATIC_PROMPT
    assert GAIA_VOICE in COMMS_NARRATOR_STATIC_PROMPT
    assert WHAT_WAS_MADE in COMMS_NARRATOR_STATIC_PROMPT
    assert NEW_MESSAGE_BREAKER in COMMS_NARRATOR_STATIC_PROMPT


@pytest.mark.unit
def test_static_narrator_prompt_obeys_comms_prompt_hygiene() -> None:
    prose = "\n".join(
        line
        for line in COMMS_NARRATOR_STATIC_PROMPT.splitlines()
        if not line.lstrip().startswith(BANNED_LITERALS_LINE_PREFIX)
    )
    assert "—" not in prose
    assert "–" not in prose
    lowered_all = COMMS_NARRATOR_STATIC_PROMPT.lower()
    for banned in (
        "isn't just",
        "isn’t just",
        "it's not a",
        "it’s not a",
        "not x, it's y",
        "but because",
    ):
        assert banned not in lowered_all
    assert "here's the thing" not in prose.lower()
    assert "here’s the thing" not in prose.lower()


@pytest.mark.unit
def test_static_narrator_prefix_is_byte_identical_across_users_and_marks_12h_breakpoint() -> None:
    cfg_a = _turn2_configurable(user_id="64b7f0c2a1d3e4f5a6b7c8d1", user_name="ZephyrUserA")
    cfg_b = _turn2_configurable(
        user_id="64b7f0c2a1d3e4f5a6b7c8d2",
        user_name="QuasarUserB",
        conversation_source=ConversationSource.TELEGRAM.value,
    )
    msgs_a = _turn2_messages(user_ask="check my mail", dynamic_stable="User Name: ZephyrUserA")
    msgs_b = _turn2_messages(
        user_ask="what's on my calendar?", dynamic_stable="User Name: QuasarUserB"
    )

    elig_a = narrator_eligibility(msgs_a, cfg_a)
    elig_b = narrator_eligibility(msgs_b, cfg_b)
    assert elig_a.eligible and elig_b.eligible

    built_a = build_narrator_messages(msgs_a, cfg_a, elig_a)
    built_b = build_narrator_messages(msgs_b, cfg_b, elig_b)

    # Static system prompt is byte-identical across users and channels with zero per-user data.
    assert built_a[0].content == built_b[0].content == COMMS_NARRATOR_STATIC_PROMPT
    assert "ZephyrUserA" not in str(built_a[0].content)
    assert "QuasarUserB" not in str(built_b[0].content)
    assert "ZephyrUserA" in str(built_a[1].content)
    assert "QuasarUserB" in str(built_b[1].content)

    # Real ChatOpenAIDirect wire body proof: gpt-6-luna, reasoning=none, zero tools, 12h breakpoint.
    client = ChatOpenAIDirect(
        model=COMMS_NARRATOR_MODEL_NAME,
        reasoning_effort=COMMS_REASONING_EFFORT,
        temperature=DEFAULT_LLM_TEMPERATURE,
        streaming=True,
        stream_usage=True,
        max_completion_tokens=OPENAI_MAX_OUTPUT_TOKENS,
        max_retries=0,
        api_key=SecretStr("sk-test"),
    )
    payload = client._get_request_payload(built_a)
    assert payload["model"] == OPENAI_AGENT_MODEL_NAME
    assert payload["reasoning"] == {"effort": "none"}
    assert payload.get("tools") is None
    input_items = payload["input"]
    assert isinstance(input_items, list)
    first_item = input_items[0]
    assert isinstance(first_item, dict)
    first_content = first_item["content"]
    assert isinstance(first_content, list)
    first_block = first_content[0]
    assert isinstance(first_block, dict)
    assert first_block["prompt_cache_breakpoint"] == {"mode": "explicit", "ttl": "12h"}


# ---------------------------------------------------------------------------
# 2. Eligibility Predicate (Fail-Closed Boundaries)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_eligibility_accepts_pure_verified_turn2_work_finished_with_cards_and_presence() -> None:
    msgs = _turn2_messages(
        extra_trailing=[
            mark(HumanMessage(content="[User moved to web]"), PRESENCE_NOTE_MARKER),
            HumanMessage(content=WORK_CARDS_NOTE.format(cards="- gmail_data: 3")),
        ]
    )
    elig = narrator_eligibility(msgs, _turn2_configurable())
    assert elig.eligible is True
    assert elig.reason == "eligible"
    assert len(elig.work_messages) == 1
    assert len(elig.card_notes) == 1
    assert elig.clock_note is not None


@pytest.mark.unit
def test_eligibility_rejects_turn1_user_message_and_missing_step() -> None:
    msgs = [
        SystemMessage(content="static"),
        HumanMessage(content="[#1] Remind me in 15", additional_kwargs={"log_seq": 1}),
    ]
    cfg_turn1 = _turn2_configurable(
        conversation_step={
            "epoch": 1,
            "batch_start": 1,
            "cause_through": 1,
            "answers": ["m1"],
            "asked": True,
        }
    )
    assert narrator_eligibility(msgs, cfg_turn1).eligible is False
    assert narrator_eligibility(msgs, cfg_turn1).reason == "turn_asked_or_missing_step"

    cfg_no_step = _turn2_configurable()
    cfg_no_step.pop("conversation_step", None)
    assert narrator_eligibility(_turn2_messages(), cfg_no_step).eligible is False


@pytest.mark.unit
@pytest.mark.parametrize(
    ("lane", "expected_reason"),
    [
        (None, "ineligible_lane"),
        (
            ModelLane(
                LLMProviderName.OPENROUTER, "openai/gpt-6-luna", None, None
            ).to_configurable(),
            "ineligible_lane",
        ),
        (
            ModelLane(
                LLMProviderName.OPENAI, "gpt-6.2-sol", {"effort": "medium"}, None
            ).to_configurable(),
            "ineligible_lane",
        ),
        (
            ModelLane(
                LLMProviderName.GEMINI, "gemini-3.1-flash-lite", None, None
            ).to_configurable(),
            "ineligible_lane",
        ),
    ],
)
def test_eligibility_rejects_non_default_comms_lanes(lane: Any, expected_reason: str) -> None:
    cfg = _turn2_configurable()
    if lane is None:
        cfg.pop(LANE_FIELD_ID, None)
    else:
        cfg[LANE_FIELD_ID] = lane
    elig = narrator_eligibility(_turn2_messages(), cfg)
    assert elig.eligible is False
    assert elig.reason == expected_reason


@pytest.mark.unit
def test_eligibility_rejects_sim_mode_disabled_and_special_run_flags(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    msgs = _turn2_messages()
    assert narrator_eligibility(msgs, _turn2_configurable(), enabled=False).reason == "disabled"
    assert (
        narrator_eligibility(msgs, _turn2_configurable(winding_down=True)).reason == "winding_down"
    )
    assert (
        narrator_eligibility(msgs, _turn2_configurable(reports_automation=True)).reason
        == "reports_automation"
    )
    assert (
        narrator_eligibility(msgs, _turn2_configurable(connected_app_grant_id="grant-1")).reason
        == "connected_app"
    )

    monkeypatch.setattr("app.agents.middleware.comms_narrator.settings.GAIA_SIM_MODE", True)
    assert narrator_eligibility(msgs, _turn2_configurable()).reason == "sim_mode"


@pytest.mark.unit
def test_eligibility_rejects_open_user_messages_in_comms_ledger() -> None:
    run_id = "conv-open-ledger-test:1.1"
    open_ledger(run_id, {1: "msg-1"}, results=[3])
    try:
        elig = narrator_eligibility(_turn2_messages(), _turn2_configurable(comms_run=run_id))
        assert elig.eligible is False
        assert elig.reason == "open_user_messages"
    finally:
        close_ledger(run_id)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("report", "expected_reason"),
    [
        (
            "Tried to send email." + outcome_delivery_note(OutcomeState.DONE, "tool call failed"),
            "outcome_not_verified",
        ),
        (
            "Which Sarah did you mean?" + outcome_delivery_note(None, None, asked=True),
            "outcome_awaits_answer",
        ),
        (
            "Gmail token expired; user needs to reconnect Gmail."
            + outcome_delivery_note(OutcomeState.DONE, None),
            "needs_reconnect_or_auth",
        ),
        (
            "x" * (COMMS_NARRATOR_MAX_REPORT_CHARS + 100),
            "report_too_large",
        ),
    ],
)
def test_eligibility_rejects_unverified_waiting_reconnect_and_oversized_reports(
    report: str, expected_reason: str
) -> None:
    elig = narrator_eligibility(_turn2_messages(report=report), _turn2_configurable())
    assert elig.eligible is False
    assert elig.reason == expected_reason


@pytest.mark.unit
@pytest.mark.parametrize(
    ("extra_msg", "expected_reason"),
    [
        (
            HumanMessage(
                content=WORK_UNFINISHED_NOTE.format(outcome="failed", report="Timed out"),
                additional_kwargs={SYSTEM_EVENT_NOTE_MARKER: True},
            ),
            "disqualifying_trailing_message",
        ),
        (
            HumanMessage(content=WORK_FILES_NOTE.format(paths="artifacts/report.pdf")),
            "has_work_files",
        ),
        (
            HumanMessage(
                content=DECIDED_APPROVALS_NOTE.format(decisions="- Send email: user said no")
            ),
            "has_decided_approvals",
        ),
        (HumanMessage(content=EMPTY_COMPLETION_RETRY_NOTICE), "disqualifying_trailing_message"),
        (
            HumanMessage(content=STILL_OPEN_NOTE.format(messages='#1 "hi"')),
            "disqualifying_trailing_message",
        ),
        (HumanMessage(content=UNTOLD_RESULT_NOTE), "disqualifying_trailing_message"),
        (HumanMessage(content=PLATFORM_DELIVERY_NOTE), "disqualifying_trailing_message"),
        (
            HumanMessage(
                content=tracked_todo_delivery_note(
                    "Watch inbox", None, None, runs_once=False, run_history=()
                )
            ),
            "disqualifying_trailing_message",
        ),
    ],
)
def test_eligibility_rejects_disqualifying_trailing_notes(
    extra_msg: HumanMessage, expected_reason: str
) -> None:
    elig = narrator_eligibility(
        _turn2_messages(extra_trailing=[extra_msg]),
        _turn2_configurable(),
    )
    assert elig.eligible is False
    assert elig.reason == expected_reason


@pytest.mark.unit
def test_eligibility_rejects_explicit_openui_request_on_renderable_surface() -> None:
    msgs = _turn2_messages(user_ask="Render an interactive chart of my expenses")
    assert narrator_eligibility(msgs, _turn2_configurable()).reason == "openui_requested"
    # On text-only Telegram, OpenUI is not rendered, so narrator remains eligible.
    tg_cfg = _turn2_configurable(conversation_source=ConversationSource.TELEGRAM.value)
    assert narrator_eligibility(msgs, tg_cfg).eligible is True


# ---------------------------------------------------------------------------
# 3. Tier A — Zero-LLM Deterministic Simple Todo Confirmations
# ---------------------------------------------------------------------------


def _create_todo_report(
    todo_fields: dict[str, Any] | None = None, *, error: str | None = None
) -> str:
    todo = {
        "id": "todo-1",
        "title": "buy milk",
        "description": None,
        "labels": [],
        "due_date": None,
        "priority": "none",
        "subtasks": [],
        "completed": False,
        "project_id": "inbox-id-123",
    }
    if todo_fields:
        todo.update(todo_fields)
    returned = FINISH_BESIDE_RETURNED.format(
        results=f"- create_todo: {json.dumps({'todo': todo, 'error': error})}"
    )
    return f'Created todo "buy milk".{returned}{outcome_delivery_note(OutcomeState.DONE, None)}'


def _fast_confirmation(
    messages: Sequence[AnyMessage],
    configurable: AgentConfigurable,
    eligibility: NarratorEligibility,
) -> str | None:
    matched = _match_fast_confirmation(messages, configurable, eligibility)
    return matched[1] if matched is not None else None


@pytest.mark.unit
def test_fast_confirmation_fires_for_single_plain_todo_and_mirrors_casing() -> None:
    report = _create_todo_report()
    cfg = _turn2_configurable()

    msgs_upper = _turn2_messages(user_ask="Add a todo: buy milk", report=report)
    elig_upper = narrator_eligibility(msgs_upper, cfg)
    assert _fast_confirmation(msgs_upper, cfg, elig_upper) == 'Added "buy milk" to your todos.'

    msgs_lower = _turn2_messages(user_ask="add buy milk", report=report)
    elig_lower = narrator_eligibility(msgs_lower, cfg)
    assert _fast_confirmation(msgs_lower, cfg, elig_lower) == 'added "buy milk" to your todos.'


@pytest.mark.unit
@pytest.mark.parametrize(
    ("ask", "todo_overrides", "cfg_overrides", "dynamic_stable"),
    [
        # Extra todo fields -> must go to Tier B LLM so nothing is dropped.
        ("Add a todo: buy milk", {"due_date": "2026-12-29T18:00:00Z"}, {}, "User Name: Ada"),
        ("Add a todo: buy milk", {"priority": "high"}, {}, "User Name: Ada"),
        ("Add a todo: buy milk", {"labels": ["groceries"]}, {}, "User Name: Ada"),
        ("Add a todo: buy milk", {"subtasks": [{"title": "oat milk"}]}, {}, "User Name: Ada"),
        ("Add a todo: buy milk", {"description": "2% organic"}, {}, "User Name: Ada"),
        # Standing instructions / preferences / writing style -> must go to Tier B LLM.
        (
            "Add a todo: buy milk",
            {},
            {},
            "User Name: Ada\n\n" + render_user_instructions("global", "Always reply in French."),
        ),
        ("Add a todo: buy milk", {}, {"writing_style": {"tone": "pirate"}}, "User Name: Ada"),
        (
            "Add a todo: buy milk",
            {},
            {"user_preferences": {"response_style": "verbose"}},
            "User Name: Ada",
        ),
        # Non-English / compound / question asks -> must go to Tier B LLM.
        ("añade leche", {}, {}, "User Name: Ada"),
        ("add buy milk and check my inbox", {}, {}, "User Name: Ada"),
        ("add buy milk?", {}, {}, "User Name: Ada"),
        # Voice / MCP channels -> must go to Tier B LLM.
        (
            "Add a todo: buy milk",
            {},
            {"conversation_source": ConversationSource.VOICE.value},
            "User Name: Ada",
        ),
        (
            "Add a todo: buy milk",
            {},
            {"conversation_source": ConversationSource.MCP.value},
            "User Name: Ada",
        ),
    ],
)
def test_fast_confirmation_defers_to_tier_b_on_nuance_or_custom_style(
    ask: str,
    todo_overrides: dict[str, Any],
    cfg_overrides: dict[str, Any],
    dynamic_stable: str,
) -> None:
    report = _create_todo_report(todo_overrides)
    msgs = _turn2_messages(user_ask=ask, report=report, dynamic_stable=dynamic_stable)
    cfg = _turn2_configurable(**cfg_overrides)
    elig = narrator_eligibility(msgs, cfg)
    assert elig.eligible is True
    assert _fast_confirmation(msgs, cfg, elig) is None


# ---------------------------------------------------------------------------
# 4. Middleware Integration: Tier A, Tier B, Fallback, Retry, and Accounting
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_middleware_routes_tier_a_with_zero_llm_calls() -> None:
    fake_llm = _RecordingConfigurableModel(responses=[AIMessage(content="should not be called")])
    mw = CommsNarratorMiddleware(chat_llm=fake_llm)
    msgs = _turn2_messages(user_ask="Add a todo: buy milk", report=_create_todo_report())
    run_cfg = _run_cfg()
    handler = AsyncMock(return_value=ModelResponse(result=[AIMessage(content="full comms")]))

    with patch("app.agents.middleware.comms_narrator.current_run_config", return_value=run_cfg):
        resp = await mw.awrap_model_call(_model_request(msgs, fake_llm), handler)

    handler.assert_not_called()
    assert fake_llm.captured_messages == []
    assert len(resp.result) == 1
    assert resp.result[0].content == 'Added "buy milk" to your todos.'
    assert resp.result[0].response_metadata.get("comms_narrator") == "fast_path"


@pytest.mark.unit
async def test_middleware_routes_tier_b_to_gpt_6_luna_with_compact_messages_and_standing_instructions() -> (
    None
):
    fake_llm = _RecordingConfigurableModel(
        responses=[AIMessage(content="You have one urgent email from Maya Lin about your lease.")]
    )
    mw = CommsNarratorMiddleware(chat_llm=fake_llm)
    stable = (
        "User Name: Ada\nUser Timezone: America/New_York\n\n"
        "User Preferences:\n- Concise replies\n\n"
        + render_user_instructions("global", "Always end with a short next step.")
    )
    msgs = _turn2_messages(
        user_ask="anything urgent in my inbox?",
        dynamic_stable=stable,
        extra_trailing=[HumanMessage(content=WORK_CARDS_NOTE.format(cards="- gmail_data: 1"))],
    )
    run_cfg = _run_cfg()
    handler = AsyncMock(return_value=ModelResponse(result=[AIMessage(content="full comms")]))

    with (
        patch("app.agents.middleware.comms_narrator.current_run_config", return_value=run_cfg),
        patch.object(ModelLane, "fallback", return_value=None),
    ):
        resp = await mw.awrap_model_call(_model_request(msgs, fake_llm), handler)

    handler.assert_not_called()
    assert resp.result[0].content == "You have one urgent email from Maya Lin about your lease."

    # Model rebound cleanly to OpenAI gpt-6-luna with reasoning cleared.
    assert len(fake_llm.captured_configs) == 1
    bound = fake_llm.captured_configs[0]
    assert bound["provider"] == LLMProviderName.OPENAI
    assert bound["model"] == COMMS_NARRATOR_MODEL_NAME
    assert "reasoning" not in bound
    bound_lane = bound[LANE_FIELD_ID]
    assert isinstance(bound_lane, dict)
    assert bound_lane.get("model") == COMMS_NARRATOR_MODEL_NAME

    # Sent compact 2-message prompt: shared static prefix + slim user context without Turn-1 bloat.
    assert len(fake_llm.captured_messages) == 1
    sent = fake_llm.captured_messages[0]
    assert len(sent) == 2
    assert isinstance(sent[0], SystemMessage)
    assert sent[0].content == COMMS_NARRATOR_STATIC_PROMPT
    assert isinstance(sent[1], HumanMessage)
    body = str(sent[1].content)
    assert "Channel: web" in body
    assert "Always end with a short next step." in body
    assert "anything urgent in my inbox?" in body
    assert "[#1]" not in body
    assert "Maya Lin" in body
    assert "Huge Turn-1 static comms prompt" not in body
    assert "Core memory block that narrator skips." not in body


@pytest.mark.unit
async def test_middleware_passes_turn1_straight_to_full_comms_handler() -> None:
    fake_llm = _RecordingConfigurableModel(responses=[AIMessage(content="wrong path")])
    mw = CommsNarratorMiddleware(chat_llm=fake_llm)
    msgs: list[AnyMessage] = [
        SystemMessage(content="static"),
        HumanMessage(content="[#1] remind me in 15", additional_kwargs={"log_seq": 1}),
    ]
    run_cfg = _run_cfg(
        conversation_step={
            "epoch": 1,
            "batch_start": 1,
            "cause_through": 1,
            "answers": ["m1"],
            "asked": True,
        }
    )
    expected = ModelResponse(result=[AIMessage(content="15 minutes or 15 hours?")])
    handler = AsyncMock(return_value=expected)

    with patch("app.agents.middleware.comms_narrator.current_run_config", return_value=run_cfg):
        resp = await mw.awrap_model_call(_model_request(msgs, fake_llm), handler)

    handler.assert_awaited_once()
    assert fake_llm.captured_messages == []
    assert resp is expected


@pytest.mark.unit
async def test_empty_completion_from_tier_b_retries_on_full_comms_handler() -> None:
    """Empty Tier-B completion triggers retry notice and falls back cleanly to full Comms."""
    fake_llm = _RecordingConfigurableModel(responses=[AIMessage(content="")])
    narrator = CommsNarratorMiddleware(chat_llm=fake_llm)
    retry_mw = EmptyCompletionRetryMiddleware()
    msgs = _turn2_messages(user_ask="check my calendar tomorrow")
    run_cfg = _run_cfg()

    full_comms_handler = AsyncMock(
        return_value=ModelResponse(
            result=[AIMessage(content="Tomorrow you have Dentist at 4:30 PM.")]
        )
    )

    async def inner(req: ModelRequest) -> ModelResponse:
        return await narrator.awrap_model_call(req, full_comms_handler)

    with (
        patch("app.agents.middleware.comms_narrator.current_run_config", return_value=run_cfg),
        patch.object(ModelLane, "fallback", return_value=None),
    ):
        resp = await retry_mw.awrap_model_call(_model_request(msgs, fake_llm), inner)

    # First call hit Tier B (empty); retry fell back cleanly to full Comms handler.
    assert len(fake_llm.captured_messages) == 1
    full_comms_handler.assert_awaited_once()
    assert resp.result[0].content == "Tomorrow you have Dentist at 4:30 PM."


@pytest.mark.unit
async def test_accounting_middleware_stacks_stay_balanced_around_tier_a_and_tier_b() -> None:
    """LLMAccountingMiddleware must leave zero dangling _start_ts/_invoke_ms stamps after narrator runs."""
    fake_llm = _RecordingConfigurableModel(responses=[AIMessage(content="All set.")])
    narrator = CommsNarratorMiddleware(chat_llm=fake_llm)
    accounting = LLMAccountingMiddleware(agent_name=COMMS_AGENT_NAME)
    run_cfg = _run_cfg()
    handler = AsyncMock(return_value=ModelResponse(result=[AIMessage(content="unused")]))

    for msgs in (
        _turn2_messages(user_ask="Add a todo: buy milk", report=_create_todo_report()),
        _turn2_messages(user_ask="check my inbox"),
    ):
        state = cast(AgentState[object], {"messages": msgs})
        with (
            patch("app.agents.middleware.accounting.current_run_config", return_value=run_cfg),
            patch("app.agents.middleware.comms_narrator.current_run_config", return_value=run_cfg),
            patch(
                "app.agents.middleware.accounting.get_budget_stop_reason",
                new=AsyncMock(
                    return_value=MagicMock(
                        wall=None, month_spent_usd=None, spent_usd=None, plan_type=None
                    )
                ),
            ),
            patch.object(ModelLane, "fallback", return_value=None),
        ):
            await accounting.abefore_model(state, MagicMock())
            resp = await accounting.awrap_model_call(
                _model_request(msgs, fake_llm),
                lambda req: narrator.awrap_model_call(req, handler),
            )
            after_state = cast(AgentState[object], {"messages": [*msgs, resp.result[0]]})
            await accounting.aafter_model(after_state, MagicMock())

    assert accounting._start_ts == {}
    assert accounting._invoke_ms == {}


@pytest.mark.unit
async def test_build_comms_graph_registers_narrator_innermost() -> None:
    """build_comms_graph attaches CommsNarratorMiddleware after EmptyCompletionRetryMiddleware."""
    from langgraph.store.memory import InMemoryStore

    from app.agents.core.graph_builder import build_graph as bg

    fake_llm = _RecordingConfigurableModel(responses=[AIMessage(content="ok")])
    fake_llm.profile = {"max_input_tokens": 100_000}
    captured_agent_config: list[Any] = []

    def spy_create_agent(*args: Any, **kwargs: Any) -> MagicMock:
        captured_agent_config.append(kwargs["agent_config"])
        builder = MagicMock()
        builder.compile.return_value = MagicMock()
        return builder

    with (
        patch.object(bg, "get_tool_registry", AsyncMock(return_value=MagicMock())),
        patch.object(bg, "comms_tool_dict", return_value={}),
        patch.object(bg, "get_catalog_store", AsyncMock(return_value=InMemoryStore())),
        patch.object(bg, "get_checkpointer_manager", AsyncMock(return_value=None)),
        patch.object(bg, "create_agent", side_effect=spy_create_agent),
    ):
        async with bg.build_comms_graph(chat_llm=fake_llm, in_memory_checkpointer=True):
            pass

    assert len(captured_agent_config) == 1
    stack = captured_agent_config[0].middleware
    empty_idx = next(
        idx for idx, mw in enumerate(stack) if isinstance(mw, EmptyCompletionRetryMiddleware)
    )
    narrator_idx = next(
        idx for idx, mw in enumerate(stack) if isinstance(mw, CommsNarratorMiddleware)
    )
    assert narrator_idx > empty_idx


# ---------------------------------------------------------------------------
# 5. Wave 1C: Expanded Tier-A Zero-LLM Instant Confirmations
# ---------------------------------------------------------------------------


def _single_tool_report(
    tool_name: str,
    payload: object,
    *,
    summary: str = "Done.",
    extra_lines: list[str] | None = None,
) -> str:
    serialized = payload if isinstance(payload, str) else json.dumps(payload)
    lines = [*(extra_lines or []), f"- {tool_name}: {serialized}"]
    returned = FINISH_BESIDE_RETURNED.format(results="\n".join(lines))
    return f"{summary}{returned}{outcome_delivery_note(OutcomeState.DONE, None)}"


def _calendar_create_payload(
    *,
    event_overrides: dict[str, Any] | None = None,
    data_overrides: dict[str, Any] | None = None,
    wrap_composio: bool = False,
    envelope_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "index": 0,
        "summary": "Dentist",
        "event_id": "evt-1",
        "calendar_id": "primary",
        "link": "https://calendar.google.com/e/evt-1",
        "start": {"dateTime": "2026-08-10T09:00:00-04:00"},
        "end": {"dateTime": "2026-08-10T10:30:00-04:00"},
        **(event_overrides or {}),
    }
    data: dict[str, Any] = {
        "created": True,
        "created_events": [event],
        "errors": [],
        **(data_overrides or {}),
    }
    if wrap_composio:
        return {"successful": True, "data": data, "error": None, **(envelope_overrides or {})}
    return data


@pytest.mark.unit
def test_fast_confirmation_update_todo_completed_and_casing() -> None:
    payload = {
        "todo": {
            "id": "todo-1",
            "title": "buy milk",
            "completed": True,
            "is_tracked": False,
            "subtasks": [],
        },
        "error": None,
    }
    report = _single_tool_report("update_todo", payload, summary='Completed todo "buy milk".')
    cfg = _turn2_configurable()

    msgs_upper = _turn2_messages(user_ask="Mark buy milk done", report=report)
    assert (
        _fast_confirmation(msgs_upper, cfg, narrator_eligibility(msgs_upper, cfg))
        == 'Marked "buy milk" done.'
    )

    msgs_lower = _turn2_messages(user_ask="check off buy milk", report=report)
    assert (
        _fast_confirmation(msgs_lower, cfg, narrator_eligibility(msgs_lower, cfg))
        == 'marked "buy milk" done.'
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    ("ask", "todo_overrides", "summary"),
    [
        # Not completed -> must go to Tier B.
        ("Mark buy milk done", {"completed": False}, 'Updated todo "buy milk".'),
        # Tracked todo or subtasks -> must go to Tier B.
        ("Mark buy milk done", {"is_tracked": True}, 'Completed todo "buy milk".'),
        (
            "Mark buy milk done",
            {"subtasks": [{"title": "oat"}]},
            'Completed todo "buy milk".',
        ),
        # Non-completion or reopen/edit asks -> must go to Tier B.
        ("Update buy milk", {}, 'Updated todo "buy milk".'),
        ("Uncheck buy milk", {}, 'Updated todo "buy milk".'),
        ("Reopen buy milk", {}, 'Updated todo "buy milk".'),
        # Worker summary warning -> must go to Tier B.
        (
            "Mark buy milk done",
            {},
            'Completed todo "buy milk". Warning: recurring copy stayed open.',
        ),
    ],
)
def test_fast_confirmation_update_todo_fails_closed(
    ask: str, todo_overrides: dict[str, Any], summary: str
) -> None:
    todo: dict[str, Any] = {
        "id": "todo-1",
        "title": "buy milk",
        "completed": True,
        "is_tracked": False,
        "subtasks": [],
        **todo_overrides,
    }
    report = _single_tool_report("update_todo", {"todo": todo, "error": None}, summary=summary)
    cfg = _turn2_configurable()
    msgs = _turn2_messages(user_ask=ask, report=report)
    assert _fast_confirmation(msgs, cfg, narrator_eligibility(msgs, cfg)) is None


@pytest.mark.unit
def test_fast_confirmation_delete_todo_and_fail_closed() -> None:
    cfg = _turn2_configurable()
    ok_report = _single_tool_report(
        "delete_todo", {"success": True, "error": None}, summary="Deleted the todo."
    )
    msgs_upper = _turn2_messages(user_ask="Delete that todo", report=ok_report)
    assert (
        _fast_confirmation(msgs_upper, cfg, narrator_eligibility(msgs_upper, cfg))
        == "Deleted that todo."
    )

    msgs_lower = _turn2_messages(user_ask="remove buy milk from my todos", report=ok_report)
    assert (
        _fast_confirmation(msgs_lower, cfg, narrator_eligibility(msgs_lower, cfg))
        == "deleted that todo."
    )

    # Error or success=False fails closed.
    bad_report = _single_tool_report(
        "delete_todo", {"success": False, "error": "not found"}, summary="Could not delete."
    )
    msgs_bad = _turn2_messages(user_ask="Delete that todo", report=bad_report)
    assert _fast_confirmation(msgs_bad, cfg, narrator_eligibility(msgs_bad, cfg)) is None

    # Multiple returned actions (e.g. list_todos + delete_todo) fails closed.
    multi_report = _single_tool_report(
        "delete_todo",
        {"success": True, "error": None},
        summary="Deleted buy milk.",
        extra_lines=['- list_todos: {"todos": [], "error": null}'],
    )
    msgs_multi = _turn2_messages(user_ask="Delete buy milk", report=multi_report)
    assert _fast_confirmation(msgs_multi, cfg, narrator_eligibility(msgs_multi, cfg)) is None


@pytest.mark.unit
def test_fast_confirmation_delete_reminder_and_create_reminder_fails_closed() -> None:
    cfg = _turn2_configurable()
    cancel_report = _single_tool_report(
        "delete_reminder_tool", {"status": "cancelled"}, summary="Cancelled reminder."
    )
    msgs_upper = _turn2_messages(user_ask="Cancel my reminder", report=cancel_report)
    assert (
        _fast_confirmation(msgs_upper, cfg, narrator_eligibility(msgs_upper, cfg))
        == "Canceled that reminder."
    )

    msgs_lower = _turn2_messages(user_ask="delete that reminder", report=cancel_report)
    assert (
        _fast_confirmation(msgs_lower, cfg, narrator_eligibility(msgs_lower, cfg))
        == "canceled that reminder."
    )

    # Failed cancel fails closed.
    err_report = _single_tool_report(
        "delete_reminder_tool", {"error": "Failed to cancel reminder"}, summary="Cancel failed."
    )
    msgs_err = _turn2_messages(user_ask="Cancel my reminder", report=err_report)
    assert _fast_confirmation(msgs_err, cfg, narrator_eligibility(msgs_err, cfg)) is None

    # create_reminder_tool returns bare string with no title/time fields -> MUST fail closed to Tier B.
    create_rem_report = _single_tool_report(
        "create_reminder_tool",
        "Reminder created successfully",
        summary='Reminder "Call Sam" set for today at 3:00 PM.',
    )
    msgs_create = _turn2_messages(user_ask="Remind me to call sam at 3pm", report=create_rem_report)
    assert _fast_confirmation(msgs_create, cfg, narrator_eligibility(msgs_create, cfg)) is None


@pytest.mark.unit
@pytest.mark.parametrize("wrap_composio", [False, True])
def test_fast_confirmation_calendar_create_timed_all_day_and_timezone_conversion(
    wrap_composio: bool,
) -> None:
    cfg = _turn2_configurable(user_timezone="America/New_York")

    # Timed event (UTC timestamps converted cleanly to America/New_York EDT = -04:00).
    timed_payload = _calendar_create_payload(
        event_overrides={
            "summary": "Dentist",
            "start": {"dateTime": "2026-08-10T13:00:00Z"},
            "end": {"dateTime": "2026-08-10T14:30:00Z"},
        },
        wrap_composio=wrap_composio,
    )
    timed_report = _single_tool_report(
        "GOOGLECALENDAR_CUSTOM_CREATE_EVENT", timed_payload, summary='Created "Dentist".'
    )
    msgs_upper = _turn2_messages(
        user_ask="Add Dentist to my calendar Aug 10 9am", report=timed_report
    )
    assert (
        _fast_confirmation(msgs_upper, cfg, narrator_eligibility(msgs_upper, cfg))
        == 'Added "Dentist" to your calendar for Mon, Aug 10, 9:00 AM to 10:30 AM.'
    )

    msgs_lower = _turn2_messages(user_ask="book dentist aug 10 at 9am", report=timed_report)
    assert (
        _fast_confirmation(msgs_lower, cfg, narrator_eligibility(msgs_lower, cfg))
        == 'added "Dentist" to your calendar for mon, aug 10, 9:00 am to 10:30 am.'
    )

    # Single-day all-day event (Google exclusive end date = next day).
    all_day_payload = _calendar_create_payload(
        event_overrides={
            "summary": "Offsite",
            "start": {"date": "2026-08-10"},
            "end": {"date": "2026-08-11"},
        },
        wrap_composio=wrap_composio,
    )
    all_day_report = _single_tool_report(
        "GOOGLECALENDAR_CUSTOM_CREATE_EVENT", all_day_payload, summary='Created "Offsite".'
    )
    msgs_all_day = _turn2_messages(user_ask="Schedule Offsite on Aug 10", report=all_day_report)
    assert (
        _fast_confirmation(msgs_all_day, cfg, narrator_eligibility(msgs_all_day, cfg))
        == 'Added "Offsite" to your calendar for Mon, Aug 10 (all day).'
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    ("ask", "payload_kwargs", "summary", "cfg_overrides"),
    [
        # Clash / warning / attendee / default in worker summary -> Tier B.
        (
            "Book Dentist Aug 10 at 9am",
            {},
            'Created "Dentist". Note: overlaps with Standup.',
            {},
        ),
        (
            "Book Dentist Aug 10 at 9am",
            {},
            'Created "Dentist" and invited sam@acme.com.',
            {},
        ),
        (
            "Book Dentist Aug 10 at 9am",
            {},
            'Created "Dentist" (defaulted duration to 30 minutes).',
            {},
        ),
        # Ask mentions attendee/with/location/timezone -> Tier B.
        ("Book lunch with Sam tomorrow", {}, 'Created "Lunch".', {}),
        ("Book Dentist at 9am EST", {}, 'Created "Dentist".', {}),
        # Secondary calendar -> Tier B so calendar name isn't dropped.
        (
            "Book Dentist Aug 10 at 9am",
            {"event_overrides": {"calendar_id": "work@group.calendar.google.com"}},
            'Created "Dentist".',
            {},
        ),
        # Multiple events or errors or unsuccessful Composio envelope -> Tier B.
        (
            "Book Dentist Aug 10 at 9am",
            {"data_overrides": {"errors": [{"index": 1, "summary": "Other", "error": "bad"}]}},
            'Created "Dentist".',
            {},
        ),
        (
            "Book Dentist Aug 10 at 9am",
            {
                "data_overrides": {
                    "created_events": [
                        {
                            "index": 0,
                            "summary": "Dentist",
                            "event_id": "evt-1",
                            "calendar_id": "primary",
                            "start": {"dateTime": "2026-08-10T09:00:00-04:00"},
                            "end": {"dateTime": "2026-08-10T10:30:00-04:00"},
                        },
                        {
                            "index": 1,
                            "summary": "Gym",
                            "event_id": "evt-2",
                            "calendar_id": "primary",
                            "start": {"dateTime": "2026-08-10T17:00:00-04:00"},
                            "end": {"dateTime": "2026-08-10T18:00:00-04:00"},
                        },
                    ]
                }
            },
            "Created 2 events.",
            {},
        ),
        (
            "Book Dentist Aug 10 at 9am",
            {
                "wrap_composio": True,
                "envelope_overrides": {"successful": False, "error": "boom"},
            },
            "Failed.",
            {},
        ),
        # Multi-day timed or multi-day all-day event -> Tier B.
        (
            "Book retreat Aug 10",
            {
                "event_overrides": {
                    "start": {"dateTime": "2026-08-10T22:00:00-04:00"},
                    "end": {"dateTime": "2026-08-11T01:00:00-04:00"},
                }
            },
            'Created "Retreat".',
            {},
        ),
        (
            "Book offsite Aug 10",
            {
                "event_overrides": {
                    "start": {"date": "2026-08-10"},
                    "end": {"date": "2026-08-12"},
                }
            },
            'Created "Offsite".',
            {},
        ),
        # UTC event with no user_timezone configured -> fail closed.
        (
            "Book Dentist Aug 10 at 9am",
            {
                "event_overrides": {
                    "start": {"dateTime": "2026-08-10T13:00:00Z"},
                    "end": {"dateTime": "2026-08-10T14:00:00Z"},
                }
            },
            'Created "Dentist".',
            {"user_timezone": ""},
        ),
    ],
)
def test_fast_confirmation_calendar_create_fails_closed(
    ask: str,
    payload_kwargs: dict[str, Any],
    summary: str,
    cfg_overrides: dict[str, Any],
) -> None:
    report = _single_tool_report(
        "GOOGLECALENDAR_CUSTOM_CREATE_EVENT",
        _calendar_create_payload(**payload_kwargs),
        summary=summary,
    )
    cfg = _turn2_configurable(**cfg_overrides)
    msgs = _turn2_messages(user_ask=ask, report=report)
    assert _fast_confirmation(msgs, cfg, narrator_eligibility(msgs, cfg)) is None


@pytest.mark.unit
@pytest.mark.parametrize("wrap_composio", [False, True])
def test_fast_confirmation_calendar_delete_and_fail_closed(wrap_composio: bool) -> None:
    cfg = _turn2_configurable()
    raw: dict[str, Any] = {
        "deleted": [{"event_id": "evt-1", "calendar_id": "primary"}],
        "not_found": [],
        "errors": [],
    }
    payload = {"successful": True, "data": raw, "error": None} if wrap_composio else raw
    report = _single_tool_report(
        "GOOGLECALENDAR_CUSTOM_DELETE_EVENT", payload, summary="Deleted event."
    )

    msgs_upper = _turn2_messages(user_ask="Cancel my Dentist event", report=report)
    assert (
        _fast_confirmation(msgs_upper, cfg, narrator_eligibility(msgs_upper, cfg))
        == "Removed that event from your calendar."
    )

    msgs_lower = _turn2_messages(user_ask="delete that calendar event", report=report)
    assert (
        _fast_confirmation(msgs_lower, cfg, narrator_eligibility(msgs_lower, cfg))
        == "removed that event from your calendar."
    )

    # Not found / errors / secondary calendar / notified attendees fail closed.
    for bad_raw, bad_summary in (
        (
            {
                "deleted": [],
                "not_found": [{"event_id": "e1", "calendar_id": "primary"}],
                "errors": [],
            },
            "Not found.",
        ),
        (
            {
                "deleted": [{"event_id": "e1", "calendar_id": "work@group.calendar.google.com"}],
                "not_found": [],
                "errors": [],
            },
            "Deleted from Work calendar.",
        ),
        (raw, "Deleted event and notified attendees."),
    ):
        bad_report = _single_tool_report(
            "GOOGLECALENDAR_CUSTOM_DELETE_EVENT", bad_raw, summary=bad_summary
        )
        msgs_bad = _turn2_messages(user_ask="Cancel that event", report=bad_report)
        assert _fast_confirmation(msgs_bad, cfg, narrator_eligibility(msgs_bad, cfg)) is None


@pytest.mark.unit
async def test_middleware_stamps_exact_tool_name_for_expanded_tier_a() -> None:
    fake_llm = _RecordingConfigurableModel(responses=[AIMessage(content="should not be called")])
    mw = CommsNarratorMiddleware(chat_llm=fake_llm)
    report = _single_tool_report(
        "GOOGLECALENDAR_CUSTOM_CREATE_EVENT",
        _calendar_create_payload(wrap_composio=True),
        summary='Created "Dentist".',
    )
    msgs = _turn2_messages(user_ask="Book Dentist Aug 10 at 9am", report=report)
    run_cfg = _run_cfg(user_timezone="America/New_York")
    handler = AsyncMock(return_value=ModelResponse(result=[AIMessage(content="full comms")]))

    with patch("app.agents.middleware.comms_narrator.current_run_config", return_value=run_cfg):
        resp = await mw.awrap_model_call(_model_request(msgs, fake_llm), handler)

    handler.assert_not_called()
    assert fake_llm.captured_messages == []
    assert (
        resp.result[0].content
        == 'Added "Dentist" to your calendar for Mon, Aug 10, 9:00 AM to 10:30 AM.'
    )
    assert resp.result[0].response_metadata.get("comms_narrator") == "fast_path"
    assert (
        resp.result[0].response_metadata.get("comms_narrator_tool")
        == "GOOGLECALENDAR_CUSTOM_CREATE_EVENT"
    )
