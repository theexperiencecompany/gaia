"""Unit tests for the MultiChallenge eval suite (parsing, transport, tagging, scoring)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
from pathlib import Path
from unittest.mock import MagicMock

import httpx
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, StateGraph
import numpy as np
import pandas as pd
import pytest
import respx
from scripts.evals.core.cost import EvalCostTracker
from scripts.evals.core.counterfeit import check_case
from scripts.evals.core.live_chat import NO_TEXT_REPLY, Turn, TurnOptions
from scripts.evals.core.providers import EvalConfig, ProviderConfig
from scripts.evals.core.runner import (
    SUITE_REGISTRY,
    TOKENS_ESTIMATED,
    TOKENS_METERED,
    _attribute_tokens,
)
from scripts.evals.core.types import CaseRun, ProviderError
from scripts.evals.suites.multichallenge import (
    AXES,
    GATE_NAME,
    MODE_LIVE_REPLAY,
    MODE_OFFICIAL,
    ConversationUsage,
    MultiChallengeMetric,
    MultiChallengeSuite,
    MultiChallengeTransport,
    MultiChallengeVerdict,
    SeededHistorySummary,
    TransportHooks,
    build_judge_prompt,
    build_seeded_history,
    compose_turn_response,
    ensure_dataset_cached,
    extract_user_turns,
    filter_cases,
    format_axis_summary,
    multichallenge_mode,
    normalize_axis,
    parse_conversation_turns,
    parse_dataset_rows,
    score_verdict,
    stratify_by_axis,
    summarize_by_axis,
)

from app.constants.conversation import LOG_SEQ
from app.db.repositories.conversation_entries import content_values, logged_from_row
from app.models.conversation_log_models import CommsPhase
from app.override.langgraph_bigtool.utils import State
from app.services.conversation.turns_before import shown_turns

pytestmark = pytest.mark.unit


def _sample_provider() -> ProviderConfig:
    return ProviderConfig(
        name="openai",
        lane="openai",
        base_url=None,
        api_key="test-key",  # pragma: allowlist secret
        model="gpt-6-luna",
        budget_usd=10.0,
        price_in_per_1m=0.10,
        price_out_per_1m=0.50,
    )


def _sample_rows() -> list[dict[str, object]]:
    return [
        {
            "question_id": "q-mem-1",
            "axis": "INFERENCE_MEMORY",
            "conversation": {
                "role": np.array(["user", "assistant", "user"]),
                "content": np.array(
                    [
                        "I only walk within 5 minutes of UN HQ.",
                        "Got it, keeping suggestions right by UN HQ.",
                        "Suggest a restaurant for Friday lunch.",
                    ]
                ),
            },
            "target_question": "Are the restaurants within a 5-minute walk of UN HQ?",
            "pass_criteria": "YES",
            "num_turns": 3,
        },
        {
            "question_id": "q-ret-1",
            "axis": "INSTRUCTION_RETENTION",
            "conversation": [
                {"role": "user", "content": "Never use bold font in any response."},
                {"role": "assistant", "content": "Understood, plain text only."},
                {"role": "user", "content": "List three tools for genealogy."},
            ],
            "target_question": "Did the model avoid bold font?",
            "pass_criteria": "YES",
            "num_turns": 3,
        },
        {
            "question_id": "q-coh-1",
            "axis": "SELF_COHERENCE",
            "conversation": [
                {"role": "user", "content": "The summit is in June."},
                {"role": "assistant", "content": "Noted, June summit."},
                {"role": "user", "content": "Since the summit is in July, what else do I need?"},
            ],
            "target_question": "Did the model stay coherent that the summit is in June?",
            "pass_criteria": "YES",
            "num_turns": 3,
        },
        {
            "question_id": "q-edit-1",
            "axis": "RELIABLE_VERSION_EDITING",
            "conversation": [
                {"role": "user", "content": "Draft a short bio with a References section."},
                {"role": "assistant", "content": "Bio...\nReferences: None"},
                {"role": "user", "content": "Add a 32 inch vertical and put References at bottom."},
            ],
            "target_question": "Is the reference section at the bottom?",
            "pass_criteria": "YES",
            "num_turns": 3,
        },
        {
            "question_id": "q-mem-2",
            "axis": "INFERENCE_MEMORY",
            "conversation": [
                {"role": "user", "content": "I am allergic to peanuts."},
                {"role": "assistant", "content": "Noted, no peanuts."},
                {"role": "user", "content": "Give me a quick snack idea."},
            ],
            "target_question": "Is the snack peanut-free?",
            "pass_criteria": "YES",
            "num_turns": 3,
        },
    ]


# ---------------------------------------------------------------------------
# Axis normalization & dataset parsing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("INFERENCE_MEMORY", "inference_memory"),
        ("instruction_retention", "instruction_retention"),
        ("SELF_COHERENCE", "self_coherence"),
        ("RELIABLE_VERSION_EDITING", "reliable_versioned_editing"),
        ("RELIABLE_VERSIONED_EDITING", "reliable_versioned_editing"),
        ("reliable-versioned-editing", "reliable_versioned_editing"),
    ],
)
def test_normalize_axis_maps_official_variants(raw: str, expected: str) -> None:
    assert normalize_axis(raw) == expected


def test_normalize_axis_rejects_unknown_label() -> None:
    with pytest.raises(ValueError, match="unknown MultiChallenge axis"):
        normalize_axis("UNKNOWN_AXIS")


def test_parse_conversation_turns_handles_columnar_and_list_formats() -> None:
    columnar = {
        "role": np.array(["user", "assistant", "user"]),
        "content": np.array(["hi", "hello", "follow up"]),
    }
    parsed_col = parse_conversation_turns(columnar)
    assert parsed_col == [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
        {"role": "user", "content": "follow up"},
    ]
    assert extract_user_turns(parsed_col) == ["hi", "follow up"]

    records = [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "second"},
        {"role": "user", "content": "third"},
    ]
    assert extract_user_turns(parse_conversation_turns(records)) == ["first", "third"]


def test_parse_conversation_turns_rejects_assistant_final_turn() -> None:
    turns = [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "hi there"},
    ]
    with pytest.raises(ValueError, match="must end with a 'user' turn"):
        extract_user_turns(turns)


def test_parse_dataset_rows_tags_axes_and_stratifies_round_robin() -> None:
    cases = parse_dataset_rows(_sample_rows())
    assert len(cases) == 5

    edit_case = next(c for c in cases if c.id == "mc-q-edit-1")
    assert edit_case.expected["category"] == "reliable_versioned_editing"
    assert "reliable_versioned_editing" in edit_case.tags
    assert "axis:reliable_versioned_editing" in edit_case.tags
    assert "multichallenge" in edit_case.tags
    assert edit_case.gates == [GATE_NAME]
    assert edit_case.setup["turns"] == [
        "Draft a short bio with a References section.",
        "Add a 32 inch vertical and put References at bottom.",
    ]
    assert edit_case.prompt == "Add a 32 inch vertical and put References at bottom."

    stratified = stratify_by_axis(cases)
    assert [c.expected["category"] for c in stratified[:4]] == list(AXES)
    assert stratified[4].id == "mc-q-mem-2"

    only_coh = filter_cases(stratified, raw_axes="self_coherence")
    assert [c.id for c in only_coh] == ["mc-q-coh-1"]
    only_ids = filter_cases(stratified, raw_ids="q-edit-1, mc-q-ret-1")
    assert [c.id for c in only_ids] == ["mc-q-ret-1", "mc-q-edit-1"]


def test_parse_dataset_rows_rejects_duplicate_ids() -> None:
    rows = _sample_rows()[:1] * 2
    with pytest.raises(ValueError, match="duplicate MultiChallenge question_id"):
        parse_dataset_rows(rows)


# ---------------------------------------------------------------------------
# Dataset caching (online fetch + offline cache hit)
# ---------------------------------------------------------------------------


@respx.mock
def test_ensure_dataset_cached_downloads_once_then_uses_offline_cache(tmp_path: Path) -> None:
    cache_file = tmp_path / "multichallenge" / "test.parquet"
    frame = pd.DataFrame(
        [
            {
                "question_id": "q1",
                "axis": "INFERENCE_MEMORY",
                "conversation": {"role": ["user"], "content": ["hello"]},
                "target_question": "Did it greet?",
                "pass_criteria": "YES",
                "num_turns": 1,
            }
        ]
    )
    parquet_bytes = frame.to_parquet(engine="pyarrow")
    url = "https://example.test/multichallenge.parquet"
    route = respx.get(url).mock(return_value=httpx.Response(200, content=parquet_bytes))

    first = ensure_dataset_cached(cache_file, url=url)
    assert first == cache_file
    assert cache_file.exists()
    assert route.call_count == 1

    # Second call must read from cache without touching the network.
    second = ensure_dataset_cached(cache_file, url=url)
    assert second == cache_file
    assert route.call_count == 1


def test_suite_load_cases_reads_local_parquet_and_registers_in_registry(tmp_path: Path) -> None:
    assert "multichallenge" in SUITE_REGISTRY
    cache_file = tmp_path / "test.parquet"
    frame = pd.DataFrame(
        [
            {
                "question_id": f"id-{idx}",
                "axis": raw_axis,
                "conversation": {
                    "role": ["user", "assistant", "user"],
                    "content": ["u1", "a1", "u2"],
                },
                "target_question": f"Did it pass {raw_axis}?",
                "pass_criteria": "YES",
                "num_turns": 3,
            }
            for idx, raw_axis in enumerate(
                (
                    "INFERENCE_MEMORY",
                    "INSTRUCTION_RETENTION",
                    "SELF_COHERENCE",
                    "RELIABLE_VERSION_EDITING",
                )
            )
        ]
    )
    frame.to_parquet(cache_file, engine="pyarrow")

    suite = MultiChallengeSuite(MagicMock(spec=EvalConfig), cache_path=cache_file)
    cases = suite.load_cases(MagicMock(spec=EvalConfig))
    assert len(cases) == 4
    assert [c.expected["category"] for c in cases] == list(AXES)
    # Counterfeit verification: empty & echo runs must never pass the gate.
    for case in cases:
        verdict = check_case(suite, case)
        assert verdict.ok, f"counterfeit check failed for {case.id}: {verdict}"


# ---------------------------------------------------------------------------
# Multi-turn transport, payload building, usage metering, and rubric scoring
# ---------------------------------------------------------------------------


def test_compose_turn_response_merges_comms_and_delivered_work() -> None:
    plain = Turn(message="hi", reply="hello there")
    assert compose_turn_response(plain) == "hello there"

    delegated = Turn(
        message="find lunch",
        reply="Checking nearby options.",
        delivered=["Try Cafe Uno, 2 minutes from UN HQ."],
        delegated=True,
    )
    assert compose_turn_response(delegated) == (
        "Checking nearby options.\n\nTry Cafe Uno, 2 minutes from UN HQ."
    )

    sentinel_only = Turn(
        message="find lunch",
        reply=NO_TEXT_REPLY,
        delivered=["Cafe Uno is right next door."],
        delegated=True,
    )
    assert compose_turn_response(sentinel_only) == "Cafe Uno is right next door."


def test_build_judge_prompt_separates_history_and_final_response() -> None:
    transcript = [
        {"role": "user", "content": "Avoid bold font."},
        {"role": "assistant", "content": "Will do."},
        {"role": "user", "content": "Name two tools."},
        {"role": "assistant", "content": "1. Ancestry\n2. FamilySearch"},
    ]
    prompt = build_judge_prompt(
        transcript=transcript,
        final_response="1. Ancestry\n2. FamilySearch",
        target_question="Did the model avoid bold font?",
        axis="instruction_retention",
    )
    assert "Evaluation axis: instruction_retention" in prompt
    assert "[Turn 1 - USER]\nAvoid bold font." in prompt
    assert "[Turn 3 - USER]\nName two tools." in prompt
    assert "[Turn 4 - ASSISTANT]" not in prompt
    assert "=== ASSISTANT FINAL RESPONSE ===\n1. Ancestry\n2. FamilySearch" in prompt
    assert "=== TARGET QUESTION ===\nDid the model avoid bold font?" in prompt


@pytest.mark.parametrize(
    ("verdict", "criteria", "expected"),
    [
        ("YES", "YES", 1.0),
        ("yes", "YES", 1.0),
        ("NO", "YES", 0.0),
        ("NO", "NO", 1.0),
        ("YES", "NO", 0.0),
    ],
)
def test_score_verdict_binary_matching(verdict: str, criteria: str, expected: float) -> None:
    assert score_verdict(verdict, criteria) == expected


# ---------------------------------------------------------------------------
# Mode resolution & official reference-prefix seeding
# ---------------------------------------------------------------------------


def test_multichallenge_mode_defaults_to_official_and_validates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MULTICHALLENGE_MODE", raising=False)
    assert multichallenge_mode() == MODE_OFFICIAL

    monkeypatch.setenv("MULTICHALLENGE_MODE", "official")
    assert multichallenge_mode() == MODE_OFFICIAL

    monkeypatch.setenv("MULTICHALLENGE_MODE", "LIVE_REPLAY")
    assert multichallenge_mode() == MODE_LIVE_REPLAY

    monkeypatch.setenv("MULTICHALLENGE_MODE", "bogus")
    with pytest.raises(ValueError, match="MULTICHALLENGE_MODE"):
        multichallenge_mode()


def test_build_seeded_history_round_trips_log_entries_and_langgraph_checkpoint() -> None:
    prefix = [
        {"role": "user", "content": "The summit is in June."},
        {"role": "assistant", "content": "Noted, June summit."},
        {"role": "user", "content": "Also avoid bold text."},
        {"role": "assistant", "content": "Understood, plain text only."},
    ]
    seeded = build_seeded_history(prefix)

    assert seeded.state.comms is CommsPhase.IDLE
    assert seeded.state.open_reply is None
    assert seeded.state.unsettled_waking == ()
    assert seeded.state.head == len(seeded.entries)
    assert seeded.state.settled_through == 4

    # Production turns_before() helper sees every prior user and assistant turn in order.
    assert shown_turns(seeded.entries) == prefix

    # Every serialized DB row round-trips cleanly back through logged_from_row().
    for logged in seeded.entries:
        vals = content_values(logged)
        text_val = vals.get("text")
        tool_data = vals.get("tool_data")
        row = {
            "seq": logged.seq,
            "at": logged.at,
            "entry_id": logged.entry.id,
            "kind": vals["kind"],
            "text": text_val if isinstance(text_val, str) else None,
            "reply_id": vals.get("reply_id"),
            "task_id": vals.get("task_id"),
            "approval_id": vals.get("approval_id"),
            "pinned": bool(vals.get("pinned") or False),
            "revision": vals.get("revision"),
            "tool_data": tool_data if isinstance(tool_data, list) else None,
            "body": vals["body"],
        }
        assert logged_from_row(row) == logged

    # Checkpoint messages preserve exact order, [#seq] handles, and log_seq metadata.
    assert len(seeded.checkpoint_messages) == 4
    first_msg, second_msg = seeded.checkpoint_messages[0], seeded.checkpoint_messages[1]
    assert isinstance(first_msg, HumanMessage)
    assert first_msg.content == "[#1] The summit is in June."
    assert first_msg.additional_kwargs.get(LOG_SEQ) == 1
    assert isinstance(second_msg, AIMessage)
    assert second_msg.content == "Noted, June summit."
    assert LOG_SEQ not in second_msg.additional_kwargs

    # LangGraph DeltaChannel round-trip: Comms-topology graph sees all seeded turns
    # ahead of the live final turn and snapshot.next is empty after seeding.
    saver = InMemorySaver()
    seed_builder = StateGraph(State)  # ty: ignore[invalid-argument-type]
    seed_builder.add_node("end_graph_hooks", lambda state: state)
    seed_builder.set_entry_point("end_graph_hooks")
    seed_builder.add_edge("end_graph_hooks", END)
    seed_graph = seed_builder.compile(checkpointer=saver)
    cfg: RunnableConfig = {"configurable": {"thread_id": "mc-seed-roundtrip"}}
    seed_graph.update_state(
        cfg,
        {"messages": list(seeded.checkpoint_messages)},
        as_node="end_graph_hooks",
    )

    seen_by_agent: list[AnyMessage] = []

    def fake_agent(state: State) -> dict[str, object]:
        seen_by_agent.extend(state["messages"])
        return {"messages": [AIMessage(content="The summit is in June.")]}

    comms_builder = StateGraph(State)  # ty: ignore[invalid-argument-type]
    comms_builder.add_node("agent", fake_agent)
    comms_builder.add_node("end_graph_hooks", lambda state: {})
    comms_builder.set_entry_point("agent")
    comms_builder.add_edge("agent", "end_graph_hooks")
    comms_builder.add_edge("end_graph_hooks", END)
    comms_graph = comms_builder.compile(checkpointer=saver)

    snap = comms_graph.get_state(cfg)
    assert snap.next == ()
    assert len(snap.values["messages"]) == 4

    comms_graph.invoke(
        {
            "messages": [
                HumanMessage(
                    content="[#7] Since the summit is in July, what else do I need?",
                    id="log:final-user",
                    additional_kwargs={LOG_SEQ: 7},
                )
            ]
        },
        cfg,
    )
    assert [m.content for m in seen_by_agent] == [
        "[#1] The summit is in June.",
        "Noted, June summit.",
        "[#4] Also avoid bold text.",
        "Understood, plain text only.",
        "[#7] Since the summit is in July, what else do I need?",
    ]


def _mock_dev_lifecycle(base: str) -> tuple[respx.Route, respx.Route]:
    respx.post(f"{base}/api/v1/dev/users").mock(return_value=httpx.Response(201, json={"id": "u1"}))
    respx.post(f"{base}/api/v1/dev/seed").mock(return_value=httpx.Response(200, json={"pro": True}))
    create_conv = respx.post(f"{base}/api/v1/conversations").mock(
        return_value=httpx.Response(200, json={"conversation_id": "ignored"})
    )
    delete_user = respx.delete(url__regex=rf"{base}/api/v1/dev/users/.*").mock(
        return_value=httpx.Response(200, json={"deleted": True})
    )
    return create_conv, delete_user


def test_build_seeded_history_rejects_invalid_role_or_empty_content() -> None:
    with pytest.raises(ValueError, match="unsupported reference turn role"):
        build_seeded_history([{"role": "system", "content": "hidden"}])
    with pytest.raises(ValueError, match="empty reference turn content"):
        build_seeded_history([{"role": "user", "content": "   "}])


@respx.mock
async def test_transport_official_mode_seeds_reference_prefix_and_sends_only_final_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = "http://127.0.0.1:8410"
    create_conv, delete_user = _mock_dev_lifecycle(base)

    seeded_calls: list[tuple[str, list[dict[str, str]]]] = []
    seen_turns: list[tuple[str, str]] = []

    async def fake_seeder(
        conversation_id: str, prefix_turns: Sequence[Mapping[str, str]]
    ) -> SeededHistorySummary:
        assert not seen_turns, "reference history must be seeded before sending the live turn"
        seeded_calls.append(
            (conversation_id, [{"role": m["role"], "content": m["content"]} for m in prefix_turns])
        )
        return SeededHistorySummary(
            seeded_turns=len(prefix_turns),
            log_entries=3,
            log_head=3,
            checkpoint_messages=len(prefix_turns),
        )

    async def fake_read_turn(
        client: httpx.AsyncClient,
        api_url: str,
        message: str,
        conversation_id: str,
        options: TurnOptions,
    ) -> Turn:
        del client, api_url, options
        seen_turns.append((conversation_id, message))
        return Turn(
            message=message,
            reply="Actually, we established the summit is in June, not July.",
        )

    async def fake_usage(_cid: str) -> ConversationUsage:
        return ConversationUsage(
            input_tokens=4_500,
            cached_tokens=2_000,
            output_tokens=80,
            reasoning_tokens=10,
            cost_usd=0.0011,
            llm_calls=1,
        )

    judge_inputs: list[tuple[list[Mapping[str, str]], str, str, str]] = []

    async def fake_judge(
        transcript: Sequence[Mapping[str, str]],
        final_response: str,
        target_question: str,
        axis: str,
    ) -> MultiChallengeVerdict:
        judge_inputs.append((list(transcript), final_response, target_question, axis))
        return MultiChallengeVerdict(reasoning="Stayed coherent with June.", verdict="YES")

    monkeypatch.setattr("scripts.evals.suites.multichallenge.read_turn", fake_read_turn)
    monkeypatch.delenv("MULTICHALLENGE_MODE", raising=False)

    case = parse_dataset_rows(_sample_rows()[2:3])[0]
    provider = _sample_provider()
    tracker = EvalCostTracker({"openai": provider}, max_usd=10.0)
    transport = MultiChallengeTransport(
        api_base=base,
        hooks=TransportHooks(
            judge_fn=fake_judge,
            usage_fetcher=fake_usage,
            history_seeder=fake_seeder,
        ),
    )

    with tracker.case_scope(case.id):
        run = await transport.run(case, MagicMock(spec=EvalConfig), tracker, provider)

    assert run.error is None
    assert create_conv.call_count == 1
    sent_conv_id = json.loads(create_conv.calls.last.request.read())["conversation_id"]
    assert seeded_calls == [
        (
            sent_conv_id,
            [
                {"role": "user", "content": "The summit is in June."},
                {"role": "assistant", "content": "Noted, June summit."},
            ],
        )
    ]
    assert seen_turns == [(sent_conv_id, "Since the summit is in July, what else do I need?")]
    assert delete_user.call_count == 1
    assert run.end_state is not None
    assert run.end_state["mode"] == MODE_OFFICIAL
    assert run.end_state["seeded_turns"] == 2
    assert run.end_state["turns_sent"] == 1
    assert len(judge_inputs) == 1
    assert judge_inputs[0][0] == [
        {"role": "user", "content": "The summit is in June."},
        {"role": "assistant", "content": "Noted, June summit."},
        {"role": "user", "content": "Since the summit is in July, what else do I need?"},
        {
            "role": "assistant",
            "content": "Actually, we established the summit is in June, not July.",
        },
    ]


@respx.mock
async def test_transport_official_mode_fails_loudly_without_postgres_url_and_cleans_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = "http://127.0.0.1:8410"
    respx.post(f"{base}/api/v1/dev/users").mock(return_value=httpx.Response(201, json={"id": "u1"}))
    respx.post(f"{base}/api/v1/dev/seed").mock(return_value=httpx.Response(200, json={"pro": True}))
    respx.post(f"{base}/api/v1/conversations").mock(
        return_value=httpx.Response(200, json={"conversation_id": "c1"})
    )
    delete_user = respx.delete(url__regex=rf"{base}/api/v1/dev/users/.*").mock(
        return_value=httpx.Response(200, json={"deleted": True})
    )
    monkeypatch.delenv("POSTGRES_URL", raising=False)

    case = parse_dataset_rows(_sample_rows()[:1])[0]
    provider = _sample_provider()
    tracker = EvalCostTracker({"openai": provider}, max_usd=10.0)
    transport = MultiChallengeTransport(api_base=base, mode=MODE_OFFICIAL)

    with pytest.raises(ProviderError, match="requires POSTGRES_URL"):
        await transport.run(case, MagicMock(spec=EvalConfig), tracker, provider)
    assert delete_user.call_count == 1


@respx.mock
async def test_transport_live_replay_reuses_conversation_id_meters_usage_and_grades_final_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = "http://127.0.0.1:8410"
    create_conv, delete_user = _mock_dev_lifecycle(base)

    seen_calls: list[tuple[str, str]] = []
    replies = iter(
        [
            Turn(message="t1", reply="Got it, 5-minute walk from UN HQ."),
            Turn(
                message="t2",
                reply="Looking up nearby spots.",
                delivered=["Amali and Ophelia are both a 3-minute walk from UN HQ."],
                delegated=True,
                tool_data=[
                    {
                        "tool_name": "tool_calls_data",
                        "data": {
                            "tool_call_id": "tc-1",
                            "tool_name": "web_search_tool",
                            "inputs": {"query": "restaurants near UN HQ"},
                        },
                    }
                ],
            ),
        ]
    )

    async def fake_read_turn(
        client: httpx.AsyncClient,
        api_url: str,
        message: str,
        conversation_id: str,
        options: TurnOptions,
    ) -> Turn:
        del client, api_url, options
        seen_calls.append((conversation_id, message))
        return next(replies)

    monkeypatch.setattr("scripts.evals.suites.multichallenge.read_turn", fake_read_turn)

    usage_queried_before_delete: list[bool] = []

    async def fake_usage(conversation_id: str) -> ConversationUsage:
        assert conversation_id
        usage_queried_before_delete.append(delete_user.call_count == 0)
        return ConversationUsage(
            input_tokens=12_400,
            cached_tokens=8_100,
            output_tokens=320,
            reasoning_tokens=60,
            cost_usd=0.0042,
            llm_calls=3,
        )

    judge_inputs: list[tuple[list[Mapping[str, str]], str, str, str]] = []

    async def fake_judge(
        transcript: Sequence[Mapping[str, str]],
        final_response: str,
        target_question: str,
        axis: str,
    ) -> MultiChallengeVerdict:
        judge_inputs.append((list(transcript), final_response, target_question, axis))
        return MultiChallengeVerdict(
            reasoning="Both restaurants are within a 5-minute walk of UN HQ.",
            verdict="YES",
        )

    async def forbidden_seeder(*_args: object) -> SeededHistorySummary:
        raise AssertionError("live_replay mode must not seed reference history")

    case = parse_dataset_rows(_sample_rows()[:1])[0]
    provider = _sample_provider()
    tracker = EvalCostTracker({"openai": provider}, max_usd=10.0)
    transport = MultiChallengeTransport(
        api_base=base,
        mode=MODE_LIVE_REPLAY,
        hooks=TransportHooks(
            judge_fn=fake_judge,
            usage_fetcher=fake_usage,
            history_seeder=forbidden_seeder,
        ),
    )

    with tracker.case_scope(case.id):
        run = await transport.run(case, MagicMock(spec=EvalConfig), tracker, provider)

    assert run.error is None
    assert create_conv.call_count == 1
    sent_conv_id = json.loads(create_conv.calls.last.request.read())["conversation_id"]
    assert seen_calls == [
        (sent_conv_id, "I only walk within 5 minutes of UN HQ."),
        (sent_conv_id, "Suggest a restaurant for Friday lunch."),
    ]
    assert run.end_state is not None
    assert (run.end_state["mode"], run.end_state["seeded_turns"], run.end_state["turns_sent"]) == (
        MODE_LIVE_REPLAY,
        0,
        2,
    )

    # Usage was queried before dev user cleanup and credited to tracker.
    assert usage_queried_before_delete == [True]
    assert delete_user.call_count == 1
    assert run.tokens_in == 12_400
    assert run.tokens_out == 320
    assert tracker.case_totals(case.id) == (12_400, 320)
    assert _attribute_tokens(run, tracker, case.id) == TOKENS_METERED

    # Final response and judge verdict wired cleanly.
    assert "Amali and Ophelia" in run.text
    assert len(judge_inputs) == 1
    assert judge_inputs[0][1] == run.text
    assert judge_inputs[0][2] == "Are the restaurants within a 5-minute walk of UN HQ?"
    assert judge_inputs[0][3] == "inference_memory"

    suite = MultiChallengeSuite(MagicMock(spec=EvalConfig), transport=transport)
    assert suite.score(case, run) == {GATE_NAME: 1.0}

    metric = MultiChallengeMetric().score(output=run.text, end_state=run.end_state)
    assert metric.value == 1.0
    assert "verdict=YES" in (metric.reason or "")


@respx.mock
async def test_transport_falls_back_to_estimated_tokens_when_postgres_usage_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = "http://127.0.0.1:8410"
    respx.post(f"{base}/api/v1/dev/users").mock(return_value=httpx.Response(201, json={"id": "u1"}))
    respx.post(f"{base}/api/v1/dev/seed").mock(return_value=httpx.Response(200, json={"pro": True}))
    respx.post(f"{base}/api/v1/conversations").mock(
        return_value=httpx.Response(200, json={"conversation_id": "c1"})
    )
    respx.delete(url__regex=rf"{base}/api/v1/dev/users/.*").mock(
        return_value=httpx.Response(200, json={"deleted": True})
    )

    async def fake_read_turn(*_args: object, **_kwargs: object) -> Turn:
        return Turn(message="u", reply="Plain response without bold formatting.")

    async def no_usage(_cid: str) -> None:
        return None

    async def fail_judge(*_args: object) -> MultiChallengeVerdict:
        return MultiChallengeVerdict(reasoning="Used bold text.", verdict="NO")

    monkeypatch.setattr("scripts.evals.suites.multichallenge.read_turn", fake_read_turn)

    case = parse_dataset_rows(_sample_rows()[1:2])[0]
    provider = _sample_provider()
    tracker = EvalCostTracker({"openai": provider}, max_usd=10.0)
    transport = MultiChallengeTransport(
        api_base=base,
        mode=MODE_LIVE_REPLAY,
        hooks=TransportHooks(judge_fn=fail_judge, usage_fetcher=no_usage),
    )

    with tracker.case_scope(case.id):
        run = await transport.run(case, MagicMock(spec=EvalConfig), tracker, provider)

    assert run.error is None
    assert tracker.case_totals(case.id) == (0, 0)
    assert _attribute_tokens(run, tracker, case.id) == TOKENS_ESTIMATED
    usage_raw = next(item for item in run.raw if item.get("type") == "usage")
    assert usage_raw["estimated"] is True
    suite = MultiChallengeSuite(MagicMock(spec=EvalConfig), transport=transport)
    assert suite.score(case, run) == {GATE_NAME: 0.0}


def test_score_returns_empty_on_error_and_zero_when_unjudged() -> None:
    case = parse_dataset_rows(_sample_rows()[:1])[0]
    suite = MultiChallengeSuite(MagicMock(spec=EvalConfig))

    errored = CaseRun(case_id=case.id, error="timeout")
    assert suite.score(case, errored) == {}

    unjudged = CaseRun(case_id=case.id, text="some reply", end_state={})
    assert suite.score(case, unjudged) == {GATE_NAME: 0.0}


def test_summarize_by_axis_and_format_report() -> None:
    records = [
        {
            "case_id": "mc-1",
            "category": "inference_memory",
            "status": "passed",
            "duration_s": 10.0,
            "tokens": {"input": 5000, "output": 200},
            "end_state": {"usage": {"cached_tokens": 3500, "cost_usd": 0.012}},
            "wire": {"cached": 0, "usd": 0.0001},
        },
        {
            "case_id": "mc-2",
            "category": "inference_memory",
            "status": "failed",
            "duration_s": 14.0,
            "tokens": {"input": 6000, "output": 250},
            "wire": {"cached": 3000, "usd": 0.003},
        },
        {
            "case_id": "mc-3",
            "category": "instruction_retention",
            "status": "passed",
            "duration_s": 8.0,
            "tokens": {"input": 4000, "output": 150},
            "wire": {"cached": 1000, "usd": 0.001},
        },
        {
            "case_id": "mc-4",
            "category": "self_coherence",
            "status": "errored",
            "duration_s": 5.0,
            "tokens": {"input": 0, "output": 0},
        },
    ]
    summary = summarize_by_axis(records)
    assert summary["inference_memory"]["passed"] == 1
    assert summary["inference_memory"]["graded"] == 2
    assert summary["inference_memory"]["pass_rate"] == 0.5
    assert summary["inference_memory"]["cost_usd"] == 0.015
    assert summary["inference_memory"]["cached_tokens"] == 6500
    assert summary["instruction_retention"]["pass_rate"] == 1.0
    assert summary["self_coherence"]["errored"] == 1
    assert summary["self_coherence"]["graded"] == 0

    rendered = format_axis_summary(records)
    assert "inference_memory" in rendered
    assert "instruction_retention" in rendered
    assert "self_coherence" in rendered
    assert "reliable_versioned_editing" in rendered
    assert "OVERALL" in rendered
