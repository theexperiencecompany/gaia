"""Unit tests for the MultiChallenge eval suite (parsing, transport, tagging, scoring)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
from pathlib import Path
from unittest.mock import MagicMock

import httpx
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
from scripts.evals.core.types import CaseRun
from scripts.evals.suites.multichallenge import (
    AXES,
    GATE_NAME,
    ConversationUsage,
    MultiChallengeMetric,
    MultiChallengeSuite,
    MultiChallengeTransport,
    MultiChallengeVerdict,
    build_judge_prompt,
    compose_turn_response,
    ensure_dataset_cached,
    extract_user_turns,
    filter_cases,
    format_axis_summary,
    normalize_axis,
    parse_conversation_turns,
    parse_dataset_rows,
    score_verdict,
    stratify_by_axis,
    summarize_by_axis,
)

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


@respx.mock
async def test_transport_reuses_conversation_id_meters_usage_and_grades_final_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = "http://127.0.0.1:8410"
    respx.post(f"{base}/api/v1/dev/users").mock(return_value=httpx.Response(201, json={"id": "u1"}))
    respx.post(f"{base}/api/v1/dev/seed").mock(return_value=httpx.Response(200, json={"pro": True}))
    create_conv = respx.post(f"{base}/api/v1/conversations").mock(
        return_value=httpx.Response(200, json={"conversation_id": "ignored"})
    )
    delete_user = respx.delete(url__regex=rf"{base}/api/v1/dev/users/.*").mock(
        return_value=httpx.Response(200, json={"deleted": True})
    )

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

    case = parse_dataset_rows(_sample_rows()[:1])[0]
    provider = _sample_provider()
    tracker = EvalCostTracker({"openai": provider}, max_usd=10.0)
    transport = MultiChallengeTransport(
        api_base=base,
        judge_fn=fake_judge,
        usage_fetcher=fake_usage,
    )

    with tracker.case_scope(case.id):
        run = await transport.run(case, MagicMock(spec=EvalConfig), tracker, provider)

    assert run.error is None
    assert create_conv.call_count == 1
    sent_conv_id = json.loads(create_conv.calls.last.request.read())["conversation_id"]
    assert len(seen_calls) == 2
    assert seen_calls[0][0] == sent_conv_id
    assert seen_calls[1][0] == sent_conv_id
    assert seen_calls[0][1] == "I only walk within 5 minutes of UN HQ."
    assert seen_calls[1][1] == "Suggest a restaurant for Friday lunch."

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
        judge_fn=fail_judge,
        usage_fetcher=no_usage,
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
