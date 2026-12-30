"""Unit tests for sticky run-start executor difficulty routing."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableBinding
from langchain_core.runnables.configurable import RunnableConfigurableFields
from langchain_core.runnables.utils import ConfigurableField
from langchain_core.tools import tool
from pydantic import SecretStr
import pytest

from app.agents.core.background import executor_runner as er
from app.agents.core.background.session import ExecutorRun, RunKind
from app.agents.core.subagents.subagent_runner import SubagentOutcome
from app.agents.llm.difficulty_router import (
    AUTO_ROUTING_MODEL_KEY,
    FRONTIER_ESCALATION_EFFORT,
    FRONTIER_ESCALATION_MODEL,
    MEDIUM_ESCALATION_EFFORT,
    AttachmentSummary,
    DifficultyTier,
    apply_executor_difficulty_routing,
    extract_attachment_names,
    is_explicit_dev_override,
    route_executor_difficulty,
)
from app.agents.llm.lane import ModelLane, apply_lane_to_config
from app.agents.llm.multimodal import image_content_block, text_content_block
from app.agents.llm.openai_direct import ChatOpenAIDirect
from app.config.settings import settings
from app.constants.llm import (
    COMMS_REASONING_EFFORT,
    DEFAULT_LLM_TEMPERATURE,
    DEFAULT_MODEL_NAME,
    LANE_FIELD_ID,
    MODEL_FIELD_ID,
    OPENAI_AGENT_MODEL_NAME,
    OPENAI_MAX_OUTPUT_TOKENS,
    REASONING_FIELD_ID,
    SIM_STUB_MODEL_NAME,
    LLMProviderName,
    OpenRouterEffort,
)
from app.models.agent_models import AgentRunnableConfig
from app.models.payment_models import PlanType
from app.models.user_models import AuthenticatedUser
from app.services import dev_agent_service as dev_service
from shared.py.wide_events import log


def _cheap_openai_lane(effort: OpenRouterEffort = "low") -> ModelLane:
    return ModelLane(
        provider=LLMProviderName.OPENAI,
        model=OPENAI_AGENT_MODEL_NAME,
        reasoning={"effort": effort},
        provider_pin=None,
    )


def _make_config(
    lane: ModelLane, *, plan_type: str | None = PlanType.PRO.value
) -> AgentRunnableConfig:
    configurable: dict[str, object] = {
        "thread_id": "executor_conv-1",
        "conversation_id": "conv-1",
        LANE_FIELD_ID: lane.to_configurable(),
        **lane.binding_keys(),
    }
    if plan_type is not None:
        configurable["plan_type"] = plan_type
    return {
        "configurable": configurable,
        "metadata": {
            "lane_provider": lane.provider.value,
            "lane_model": lane.model or "default",
        },
        "agent_name": "executor_agent",
    }


EVERYDAY_ASSISTANT_PROMPTS: tuple[str, ...] = (
    "Check my unread emails from Priya",
    "How many unread emails do I have?",
    "What meetings do I have tomorrow?",
    "How many meetings do I have on Friday?",
    "Send an email to Alex saying I'll be 10 minutes late",
    "Draft a reply to Sarah's email about the offsite",
    "Remind me to call Mom at 6pm",
    "Add a todo to buy groceries",
    "What's the weather in San Francisco tomorrow?",
    "Check #engineering on Slack for any mentions of me",
    "List my open Linear tickets",
    "Summarize the latest PR on GitHub for gaia",
    "Search my Notion for Q3 roadmap notes",
    "Pause my morning briefing workflow",
    "List my workflows",
    "Create a workflow that summarizes my inbox every morning at 8am",
    "Am I free between 2pm and 4pm on Thursday?",
    "Cancel my 3pm dentist appointment",
    "What GAIA plan am I on?",
    "Did my Amazon package arrive?",
    "Who won the NBA game last night?",
    "What time is it in Tokyo?",
    "Move my standup to 10:30am",
    "Show my overdue tasks",
    "Reply to John on WhatsApp that I'm on my way",
    "Find restaurants near SoHo open past 10pm",
    "What's the stock price of NVDA?",
    "Create a calendar event for dinner with Maya on Saturday at 7pm",
    "Check if there are any urgent messages in Gmail or Slack",
    "Summarize what happened in my inbox overnight",
)


@pytest.mark.unit
@pytest.mark.parametrize("prompt", EVERYDAY_ASSISTANT_PROMPTS)
def test_everyday_assistant_prompts_stay_on_default_cheap_lane(prompt: str) -> None:
    base = _cheap_openai_lane("low")
    decision = route_executor_difficulty(base_lane=base, user_request=prompt, plan_type="pro")

    assert decision.tier in (DifficultyTier.TRIVIAL, DifficultyTier.LOW)
    assert decision.lane.provider is LLMProviderName.OPENAI
    assert decision.lane.model == OPENAI_AGENT_MODEL_NAME
    assert decision.escalated is False


TRIVIAL_EVERYDAY_PROMPTS: tuple[str, ...] = (
    "add buy milk to my todos",
    "Add a todo: buy milk",
    "Add a todo to buy groceries",
    "mark buy milk done",
    "mark 'buy milk' as complete",
    "list my todos",
    "Show my overdue tasks",
    "Is there anything on my todo list right now?",
    "Remind me to call Mom at 6pm",
    "Remind me in 5 minutes to stretch",
    "Set a reminder for Saturday at 09:30 to drive to the coast",
    "What's on my calendar today?",
    "What's on my calendar tomorrow?",
    "What meetings do I have tomorrow?",
    "Check what events I have on my calendar tomorrow",
    "What's the weather in Tokyo right now?",
    "What's the weather in San Francisco tomorrow?",
    "Check my latest emails",
    "Check my unread emails from Priya",
    "How many unread emails do I have?",
)


@pytest.mark.unit
@pytest.mark.parametrize("prompt", TRIVIAL_EVERYDAY_PROMPTS)
def test_trivial_everyday_prompts_drop_reasoning_on_direct_openai_low_lane(prompt: str) -> None:
    base = _cheap_openai_lane("low")
    decision = route_executor_difficulty(base_lane=base, user_request=prompt, plan_type="pro")

    assert decision.tier is DifficultyTier.TRIVIAL
    assert decision.lane.provider is LLMProviderName.OPENAI
    assert decision.lane.model == OPENAI_AGENT_MODEL_NAME
    assert decision.lane.reasoning is None
    assert decision.escalated is False
    assert decision.reasons == ("trivial_everyday",)


NON_TRIVIAL_LOW_PROMPTS: tuple[str, ...] = (
    "Add a todo.",
    "Remind me to call the plumber.",
    "remind me about the standup in 15",
    "set a reminder for 03/04 at 9am to renew the passport",
    "What's the weather like?",
    "Add a todo: buy milk, then list all my todos",
    "Add a todo: buy milk and remind me at 6pm",
    "Remind me every weekday at 8:30am to take my meds",
    "Add a todo: file the quarterly taxes — tag it finance and urgent",
    "Add a todo: submit the visa application, due on the 3rd at 09:00",
    "Add a todo: confirm the catering with Ffion Llewellyn-Hughes for the 12th",
    "Start a tracked todo: prepare the investor deck",
    "Add a todo: email the signed NDA to r.okonkwo+legal@brightpath.co.uk",
    "What's the weather in Oslo? If it's below 5 degrees, add a todo to pack a coat",
    "What's the current temperature in Mumbai, in both Celsius and Fahrenheit?",
    "Do I have any clashes tomorrow?",
    "Give me a summary of my whole inbox",
)


@pytest.mark.unit
@pytest.mark.parametrize("prompt", NON_TRIVIAL_LOW_PROMPTS)
def test_ambiguous_multi_step_or_complex_prompts_never_hit_trivial(prompt: str) -> None:
    base = _cheap_openai_lane("low")
    decision = route_executor_difficulty(base_lane=base, user_request=prompt, plan_type="pro")

    assert decision.tier is DifficultyTier.LOW
    assert decision.lane == base
    assert decision.escalated is False


@pytest.mark.unit
def test_trivial_tier_respects_medium_base_lane_non_openai_attachments_and_override() -> None:
    prompt = "Add a todo: buy milk"

    # Background/workflow base lanes (effort="medium") must never be downgraded to TRIVIAL.
    medium_base = _cheap_openai_lane("medium")
    dec_med = route_executor_difficulty(base_lane=medium_base, user_request=prompt, plan_type="pro")
    assert dec_med.tier is DifficultyTier.LOW
    assert dec_med.lane == medium_base

    # Non-OpenAI providers must never drop reasoning to None via TRIVIAL.
    or_base = ModelLane(
        provider=LLMProviderName.OPENROUTER,
        model=DEFAULT_MODEL_NAME,
        reasoning={"effort": "low"},
        provider_pin=None,
    )
    dec_or = route_executor_difficulty(base_lane=or_base, user_request=prompt, plan_type="pro")
    assert dec_or.tier is DifficultyTier.LOW
    assert dec_or.lane == or_base

    # Any attachment disqualifies TRIVIAL even for an unrecognized file extension.
    low_base = _cheap_openai_lane("low")
    dec_att = route_executor_difficulty(
        base_lane=low_base,
        user_request=prompt,
        attachments=("notes.bin",),
        plan_type="pro",
    )
    assert dec_att.tier is DifficultyTier.LOW
    assert dec_att.lane == low_base

    # Explicit overrides always win.
    dec_ovr = route_executor_difficulty(
        base_lane=low_base,
        user_request=prompt,
        plan_type="pro",
        explicit_override=True,
    )
    assert dec_ovr.tier is DifficultyTier.LOW
    assert dec_ovr.lane == low_base
    assert dec_ovr.reasons == ("explicit_override",)


@pytest.mark.unit
def test_trivial_routing_rebinds_config_and_sends_effort_none_with_tools_on_openai_direct() -> None:
    log.reset()
    base = _cheap_openai_lane("low")
    config = _make_config(base)

    with patch.object(settings, "DEV_DEFAULT_MODEL", None):
        decision = apply_executor_difficulty_routing(
            config,
            task="Add buy milk to my todos",
            source_configurable={"user_request": "Add buy milk to my todos"},
            resumes=False,
        )

    assert decision is not None
    assert decision.tier is DifficultyTier.TRIVIAL
    assert decision.escalated is False
    assert "reasoning" not in config["configurable"]
    stored_lane = ModelLane.from_configurable(config["configurable"][LANE_FIELD_ID])
    assert stored_lane is not None
    assert stored_lane.reasoning is None
    assert log.get().get("difficulty_routing") == {
        "difficulty_tier": "trivial",
        "routed_lane": f"openai:{OPENAI_AGENT_MODEL_NAME}",
        "routed_effort": "none",
        "routed_reasons": ["trivial_everyday"],
        "escalated": False,
    }

    @tool
    def create_todo(title: str) -> str:
        """Create a single todo item."""
        return title

    base_llm = ChatOpenAIDirect(
        model=OPENAI_AGENT_MODEL_NAME,
        reasoning_effort=COMMS_REASONING_EFFORT,
        temperature=DEFAULT_LLM_TEMPERATURE,
        streaming=True,
        stream_usage=True,
        max_completion_tokens=OPENAI_MAX_OUTPUT_TOKENS,
        max_retries=0,
        api_key=SecretStr("sk-test"),
    ).configurable_fields(
        model_name=ConfigurableField(id=MODEL_FIELD_ID),
        reasoning=ConfigurableField(id=REASONING_FIELD_ID),
    )
    assert isinstance(base_llm, RunnableConfigurableFields)
    inner, _ = base_llm._prepare({"configurable": config["configurable"]})
    assert isinstance(inner, ChatOpenAIDirect)
    bound = inner.bind_tools([create_todo])
    assert isinstance(bound, RunnableBinding)
    payload = inner._get_request_payload(
        [HumanMessage(content="Add buy milk to my todos")],
        **bound.kwargs,
    )
    assert payload["model"] == OPENAI_AGENT_MODEL_NAME
    assert payload["reasoning"] == {"effort": "none"}
    tools_payload = payload["tools"]
    assert isinstance(tools_payload, list)
    assert len(tools_payload) == 1


@pytest.mark.unit
@pytest.mark.parametrize("filename", ["chess.png", "chart.jpg", "worksheet.JPEG", "diagram.webp"])
def test_image_attachments_escalate_to_frontier_model(filename: str) -> None:
    base = _cheap_openai_lane("low")
    decision = route_executor_difficulty(
        base_lane=base,
        user_request="What is the best next move for black in this image?",
        attachments=(filename,),
        plan_type=PlanType.PRO.value,
    )

    assert decision.tier is DifficultyTier.FRONTIER
    assert decision.escalated is True
    assert decision.lane.provider is LLMProviderName.OPENAI
    assert decision.lane.model == FRONTIER_ESCALATION_MODEL
    assert decision.lane.reasoning == {"effort": FRONTIER_ESCALATION_EFFORT}
    assert "dense_image_attachment" in decision.reasons


@pytest.mark.unit
def test_inline_image_blocks_escalate_to_frontier() -> None:
    base = _cheap_openai_lane("low")
    decision = route_executor_difficulty(
        base_lane=base,
        user_request="Read the values from this screenshot",
        attachments=AttachmentSummary(has_inline_images=True),
        plan_type=PlanType.PRO.value,
    )

    assert decision.tier is DifficultyTier.FRONTIER
    assert decision.lane.model == FRONTIER_ESCALATION_MODEL
    assert "dense_image_attachment" in decision.reasons


@pytest.mark.unit
@pytest.mark.parametrize(
    "prompt",
    [
        "Think deeply about the tradeoffs between these two architectures",
        "Run deep research on solid-state battery supply chains in 2026",
        "Give me a thorough analysis of our Q3 churn drivers",
        "Write a comprehensive report comparing the three regulatory proposals",
    ],
)
def test_explicit_deep_analysis_requests_escalate_to_frontier(prompt: str) -> None:
    base = _cheap_openai_lane("low")
    decision = route_executor_difficulty(
        base_lane=base,
        user_request=prompt,
        plan_type=PlanType.PRO.value,
    )

    assert decision.tier is DifficultyTier.FRONTIER
    assert decision.escalated is True
    assert decision.lane.model == FRONTIER_ESCALATION_MODEL
    assert "explicit_deep_analysis" in decision.reasons


@pytest.mark.unit
def test_multi_document_synthesis_escalates_to_frontier() -> None:
    base = _cheap_openai_lane("low")
    decision = route_executor_difficulty(
        base_lane=base,
        user_request="Cross-reference the invoices in the PDF against the Q4 spreadsheet and reconcile discrepancies",
        attachments=("invoices.pdf", "q4_ledger.xlsx"),
        plan_type=PlanType.PRO.value,
    )

    assert decision.tier is DifficultyTier.FRONTIER
    assert decision.escalated is True
    assert decision.lane.model == FRONTIER_ESCALATION_MODEL
    assert "multi_document_synthesis" in decision.reasons


@pytest.mark.unit
@pytest.mark.parametrize(
    "filename",
    ["budget.xlsx", "deck.pptx", "report.pdf", "archive.zip", "data.csv", "recipe.mp3"],
)
def test_single_structured_file_attachment_uses_medium_effort_cheap_lane(filename: str) -> None:
    base = _cheap_openai_lane("low")
    decision = route_executor_difficulty(
        base_lane=base,
        user_request="Summarize the contents of the attached file",
        attachments=(filename,),
        plan_type=PlanType.PRO.value,
    )

    assert decision.tier is DifficultyTier.MEDIUM
    assert decision.escalated is True
    assert decision.lane.model == OPENAI_AGENT_MODEL_NAME
    assert decision.lane.reasoning == {"effort": MEDIUM_ESCALATION_EFFORT}
    assert "structured_file_attachment" in decision.reasons


@pytest.mark.unit
@pytest.mark.parametrize(
    ("prompt", "expected_reason"),
    [
        (
            "Calculate the percentage increase in revenue from 2024 to 2025 rounded to the nearest tenth",
            "analytical_computation",
        ),
        (
            "How many slides in this presentation mention crustaceans?",
            "analytical_computation",
        ),
        (
            "What is the absolute difference between these two population figures?",
            "analytical_computation",
        ),
        (
            "Verify whether every speaker on the list attended and sort them in alphabetical order",
            "structured_verification",
        ),
        (
            "Check the revision history on the Wikipedia page for double effect",
            "multi_step_research",
        ),
        (
            "Here's a fun riddle about three doors and ping-pong balls",
            "multi_step_research",
        ),
        (
            "As of the 2020 census, what was the population difference between the largest and smallest counties? Report the integer difference.",
            "analytical_computation",
        ),
        (
            "Return the semicolon-separated numbers in the order of the alphabetized chemicals.",
            "structured_verification",
        ),
        (
            "Give the setting exactly as it appears in the first scene heading of the official script.",
            "structured_verification",
        ),
        (
            "Where were the specimens described in the 2010 paper deposited? Just give me the city name without abbreviations.",
            "structured_verification",
        ),
        (
            "How many images are there in the latest 2022 English Wikipedia article?",
            "multi_step_research",
        ),
        (
            "In the YouTube 360 VR video from March 2018, what number was mentioned first?",
            "multi_step_research",
        ),
        (
            "What is the last word before the second chorus of the fifth single from the sixth studio album?",
            "multi_step_research",
        ),
        (
            "If articles relied on statistical significance with a p-value of 0.04, round the value up to the next integer.",
            "analytical_computation",
        ),
        (
            "This secret message is encrypted in the Caesar cipher. What does it say?",
            "analytical_computation",
        ),
    ],
)
def test_analytical_and_verification_prompts_use_medium_effort_cheap_lane(
    prompt: str, expected_reason: str
) -> None:
    base = _cheap_openai_lane("low")
    decision = route_executor_difficulty(
        base_lane=base,
        user_request=prompt,
        plan_type=PlanType.PRO.value,
    )

    assert decision.tier is DifficultyTier.MEDIUM
    assert decision.escalated is True
    assert decision.lane.model == OPENAI_AGENT_MODEL_NAME
    assert decision.lane.reasoning == {"effort": MEDIUM_ESCALATION_EFFORT}
    assert expected_reason in decision.reasons


@pytest.mark.unit
def test_free_plan_caps_frontier_escalation_at_medium_cheap_lane() -> None:
    """Free users ($0.05/day budget) must never jump to 12.5x frontier pricing in one turn."""
    base = _cheap_openai_lane("low")
    decision = route_executor_difficulty(
        base_lane=base,
        user_request="Solve this chess board",
        attachments=("board.png",),
        plan_type=PlanType.FREE.value,
    )

    assert decision.tier is DifficultyTier.MEDIUM
    assert decision.escalated is True
    assert decision.lane.model == OPENAI_AGENT_MODEL_NAME
    assert decision.lane.reasoning == {"effort": MEDIUM_ESCALATION_EFFORT}
    assert "dense_image_attachment" in decision.reasons
    assert "frontier_capped_to_medium" in decision.reasons


@pytest.mark.unit
def test_non_openai_openrouter_lane_caps_frontier_to_medium_without_invalid_model_slug() -> None:
    base = ModelLane(
        provider=LLMProviderName.OPENROUTER,
        model=DEFAULT_MODEL_NAME,
        reasoning={"effort": "low"},
        provider_pin=None,
    )
    decision = route_executor_difficulty(
        base_lane=base,
        user_request="Analyze this chart image",
        attachments=("chart.png",),
        plan_type=PlanType.PRO.value,
    )

    assert decision.tier is DifficultyTier.MEDIUM
    assert decision.lane.provider is LLMProviderName.OPENROUTER
    assert decision.lane.model == DEFAULT_MODEL_NAME
    assert decision.lane.reasoning == {"effort": MEDIUM_ESCALATION_EFFORT}
    assert "frontier_capped_to_medium" in decision.reasons


@pytest.mark.unit
def test_explicit_override_always_wins_even_on_frontier_signals() -> None:
    base = _cheap_openai_lane("low")
    decision = route_executor_difficulty(
        base_lane=base,
        user_request="Think deeply and solve this chess board image",
        attachments=("board.png",),
        plan_type=PlanType.PRO.value,
        explicit_override=True,
    )

    assert decision.lane == base
    assert decision.escalated is False
    assert decision.reasons == ("explicit_override",)


@pytest.mark.unit
def test_sim_stub_custom_and_already_stronger_lanes_are_never_modified() -> None:
    sim_lane = ModelLane(
        provider=LLMProviderName.OPENAI,
        model=SIM_STUB_MODEL_NAME,
        reasoning=None,
        provider_pin=None,
    )
    custom_lane = ModelLane(
        provider=LLMProviderName.CUSTOM,
        model="local-qwen",
        reasoning=None,
        provider_pin=None,
    )
    astra_lane = ModelLane(
        provider=LLMProviderName.OPENAI,
        model="gpt-6.3-astra",
        reasoning={"effort": "high"},
        provider_pin=None,
    )

    for lane, expected_reason in (
        (sim_lane, "non_routable_lane"),
        (custom_lane, "non_routable_lane"),
        (astra_lane, "already_stronger_lane"),
    ):
        decision = route_executor_difficulty(
            base_lane=lane,
            user_request="Think deeply about this chart",
            attachments=("chart.png",),
            plan_type=PlanType.PRO.value,
        )
        assert decision.lane == lane
        assert decision.escalated is False
        assert decision.reasons == (expected_reason,)


@pytest.mark.unit
def test_verbatim_user_request_takes_precedence_over_internal_task_boilerplate() -> None:
    """Internal prompt wrappers in task must not trigger escalation for an everyday user request."""
    base = _cheap_openai_lane("low")
    decision = route_executor_difficulty(
        base_lane=base,
        user_request="Check if Priya emailed me about dinner",
        task="Check inbox. Verify whether all items match and provide a comprehensive report.",
        plan_type=PlanType.PRO.value,
    )

    assert decision.tier is DifficultyTier.LOW
    assert decision.escalated is False
    assert decision.lane == base


@pytest.mark.unit
def test_extract_attachment_names_reads_uploaded_files_inline_headers_and_media_blocks() -> None:
    uploaded_msg = HumanMessage(
        content=(
            "Review these files\n\n"
            "[Uploaded files]\n"
            "- board_position.png  (id: f1)  →  `/workspace/sessions/c1/user-uploaded/board_position.png`\n"
            "    summary: A chess board\n"
            "- budget.xlsx  (id: f2), not on disk, use `search_uploaded_files`\n\n"
            "How to work with these files:"
        )
    )
    media_msg = HumanMessage(
        content=[
            text_content_block("See attached"),
            image_content_block("AAAA", "image/png"),
        ]
    )
    task = "Question\n\n[Attachment: script.py]\nprint(1)\n[/Attachment]"

    names, has_inline = extract_attachment_names([uploaded_msg, media_msg], task)

    assert names == ("script.py", "board_position.png", "budget.xlsx")
    assert has_inline is True


@pytest.mark.unit
def test_apply_lane_to_config_updates_configurable_in_place_and_clears_stale_keys() -> None:
    old_lane = ModelLane(
        provider=LLMProviderName.OPENROUTER,
        model="minimax/minimax-m3",
        reasoning={"effort": "low"},
        provider_pin={"provider": {"only": ["minimax"]}},
    )
    config = _make_config(old_lane)
    original_configurable = config["configurable"]
    assert "model_kwargs" in original_configurable

    new_lane = ModelLane(
        provider=LLMProviderName.OPENAI,
        model=FRONTIER_ESCALATION_MODEL,
        reasoning={"effort": FRONTIER_ESCALATION_EFFORT},
        provider_pin=None,
    )
    apply_lane_to_config(config, new_lane)

    # Preserves dict identity so ctx.configurable stays synchronized with ctx.config["configurable"].
    assert config["configurable"] is original_configurable
    assert "model_kwargs" not in original_configurable
    assert original_configurable["provider"] == LLMProviderName.OPENAI
    assert original_configurable["model"] == FRONTIER_ESCALATION_MODEL
    assert original_configurable["reasoning"] == {"effort": FRONTIER_ESCALATION_EFFORT}
    assert ModelLane.from_configurable(original_configurable[LANE_FIELD_ID]) == new_lane
    assert config["metadata"]["lane_provider"] == "openai"
    assert config["metadata"]["lane_model"] == FRONTIER_ESCALATION_MODEL


@pytest.mark.unit
def test_apply_executor_difficulty_routing_logs_wide_event_and_skips_resumes() -> None:
    log.reset()
    base = _cheap_openai_lane("low")
    config = _make_config(base)

    # Resumed runs never re-route (sticky across pause/resume checkpoints).
    resumed = apply_executor_difficulty_routing(
        config,
        task="Think deeply about this",
        source_configurable={"user_request": "Think deeply about this"},
        resumes=True,
    )
    assert resumed is None
    assert config["configurable"]["model"] == OPENAI_AGENT_MODEL_NAME

    # Fresh run routes once and stamps difficulty_routing onto the wide event.
    with patch.object(settings, "DEV_DEFAULT_MODEL", None):
        decision = apply_executor_difficulty_routing(
            config,
            task="Calculate the percentage increase rounded to the nearest tenth",
            source_configurable={
                "user_request": "Calculate the percentage increase rounded to the nearest tenth"
            },
            resumes=False,
        )

    assert decision is not None
    assert decision.tier is DifficultyTier.MEDIUM
    assert config["configurable"]["reasoning"] == {"effort": MEDIUM_ESCALATION_EFFORT}
    recorded = log.get().get("difficulty_routing")
    assert recorded == {
        "difficulty_tier": "medium",
        "routed_lane": f"openai:{OPENAI_AGENT_MODEL_NAME}",
        "routed_effort": "medium",
        "routed_reasons": ["analytical_computation"],
        "escalated": True,
    }


@pytest.mark.unit
def test_is_explicit_dev_override_handles_auto_explicit_and_env_default() -> None:
    with patch.object(settings, "DEV_DEFAULT_MODEL", "gpt-6-luna-high"):
        assert is_explicit_dev_override(AUTO_ROUTING_MODEL_KEY) is False
        assert is_explicit_dev_override("gpt-6.3-astra") is True
        assert is_explicit_dev_override(None) is True

    with patch.object(settings, "DEV_DEFAULT_MODEL", None):
        assert is_explicit_dev_override(AUTO_ROUTING_MODEL_KEY) is False
        assert is_explicit_dev_override("gpt-6-luna-high") is True
        assert is_explicit_dev_override(None) is False


@pytest.mark.unit
async def test_executor_runner_routes_once_at_run_start_for_image_upload() -> None:
    base = _cheap_openai_lane("low")
    config = _make_config(base)
    ctx = SimpleNamespace(
        config=config,
        configurable=config["configurable"],
        initial_state={
            "messages": [
                HumanMessage(
                    content=(
                        "Find the next move\n\n"
                        "[Uploaded files]\n"
                        "- chess_puzzle.png  (id: f1)  →  `/workspace/sessions/c1/user-uploaded/chess_puzzle.png`\n\n"
                        "How to work with these files:"
                    )
                )
            ]
        },
    )
    run = ExecutorRun(
        stream_id="stream-1",
        conversation_id="conv-1",
        user=AuthenticatedUser(user_id="u1"),
        kind=RunKind.LIVE,
        task_id="task-1",
        user_message_id=None,
        bot_message_id=None,
    )

    with (
        patch.object(settings, "DEV_DEFAULT_MODEL", None),
        patch.object(er, "prepare_executor_execution", AsyncMock(return_value=(ctx, None))),
        patch.object(er, "make_session_writer", lambda _sid: None),
        patch.object(
            er, "execute_subagent_stream", AsyncMock(return_value=SubagentOutcome(text="Rd5"))
        ),
    ):
        result = await er._execute_executor(
            "Find the next move",
            {"user_request": "Find the next move"},
            run,
        )

    assert result.type == "final"
    assert config["configurable"]["model"] == FRONTIER_ESCALATION_MODEL
    assert config["configurable"]["reasoning"] == {"effort": FRONTIER_ESCALATION_EFFORT}


@pytest.mark.unit
async def test_dev_agent_service_supports_auto_routing_and_respects_explicit_override() -> None:
    user_doc = SimpleNamespace(id="u1", email="dev@gaia.local", name="Dev", onboarding=None)

    async def _run(model: str | None) -> AgentRunnableConfig:
        base = _cheap_openai_lane("low")
        config = _make_config(base)
        ctx = SimpleNamespace(
            agent_name="executor_agent",
            config=config,
            configurable=config["configurable"],
            initial_state={
                "messages": [
                    HumanMessage(
                        content=(
                            "Solve this\n\n"
                            "[Uploaded files]\n"
                            "- sheet.png  (id: f1)  →  `/workspace/sessions/c1/user-uploaded/sheet.png`\n\n"
                            "How to work with these files:"
                        )
                    )
                ]
            },
        )
        with (
            patch.object(settings, "DEV_DEFAULT_MODEL", None),
            patch.object(dev_service, "require_dev_user", AsyncMock(return_value=user_doc)),
            patch.object(dev_service, "ensure_dev_conversation", AsyncMock()),
            patch.object(
                dev_service,
                "build_agent_config",
                AsyncMock(return_value={"configurable": {"thread_id": "conv-1"}}),
            ),
            patch.object(
                dev_service, "prepare_executor_execution", AsyncMock(return_value=(ctx, None))
            ),
            patch.object(
                dev_service,
                "execute_subagent_stream",
                AsyncMock(return_value=SubagentOutcome(text="done")),
            ),
        ):
            await dev_service.run_executor_direct(
                "dev@gaia.local", "Solve this", "conv-1", model=model
            )
        return config

    auto_cfg = await _run(AUTO_ROUTING_MODEL_KEY)
    assert auto_cfg["configurable"]["model"] == FRONTIER_ESCALATION_MODEL

    explicit_cfg = await _run("gpt-6-luna-high")
    assert explicit_cfg["configurable"]["model"] == OPENAI_AGENT_MODEL_NAME


@pytest.mark.unit
def test_frontier_escalation_stays_on_gpt_6_luna_high_and_never_routes_to_gpt_6_2_sol() -> None:
    """Default auto-routing must never escalate to gpt-6.2-sol; it uses gpt-6-luna at high effort."""
    assert FRONTIER_ESCALATION_MODEL == OPENAI_AGENT_MODEL_NAME
    assert FRONTIER_ESCALATION_MODEL != "gpt-6.2-sol"
    assert FRONTIER_ESCALATION_EFFORT == "high"

    base = _cheap_openai_lane("low")
    decision = route_executor_difficulty(
        base_lane=base,
        user_request="Think deeply about the tradeoffs between these two architectures",
        plan_type=PlanType.PRO.value,
    )
    assert decision.tier is DifficultyTier.FRONTIER
    assert decision.escalated is True
    assert decision.lane.model == OPENAI_AGENT_MODEL_NAME
    assert decision.lane.reasoning == {"effort": "high"}

    explicit_sol_lane = ModelLane(
        provider=LLMProviderName.OPENAI,
        model="gpt-6.2-sol",
        reasoning={"effort": "medium"},
        provider_pin=None,
    )
    bypass = route_executor_difficulty(
        base_lane=explicit_sol_lane,
        user_request="Add a todo: buy milk",
        plan_type=PlanType.PRO.value,
    )
    assert bypass.lane == explicit_sol_lane
    assert bypass.escalated is False
    assert bypass.reasons == ("already_stronger_lane",)
