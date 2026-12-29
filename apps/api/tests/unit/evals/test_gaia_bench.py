"""GAIA-Bench formatting contract, answer extraction, and real dev-executor telemetry wiring."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import httpx
import pytest
import respx
from scripts.evals.core.cost import EvalCostTracker
from scripts.evals.core.providers import EvalConfig, ProviderConfig
from scripts.evals.core.runner import TOKENS_ESTIMATED, TOKENS_METERED, _attribute_tokens
from scripts.evals.core.types import Case
from scripts.evals.suites.gaia_bench import (
    CONTRACT_LINE,
    DEV_API_BASE,
    FINAL_ANSWER_REMINDER,
    UPLOAD_CONTENT_TYPES,
    DevExecutorTransport,
    GaiaBenchSuite,
    extract_final_answer,
    question_scorer,
)

pytestmark = pytest.mark.unit


def test_contract_line_states_official_gaia_formatting_rules() -> None:
    lowered = CONTRACT_LINE.lower()
    assert "final answer:" in lowered
    assert "plain text" in lowered
    assert "no commas" in lowered
    assert "no units" in lowered
    assert "no articles" in lowered
    assert "no abbreviations" in lowered
    assert "comma separated list" in lowered


def test_upload_content_types_include_audio_zip_and_pdb() -> None:
    assert UPLOAD_CONTENT_TYPES[".mp3"] == "audio/mpeg"
    assert UPLOAD_CONTENT_TYPES[".zip"] == "application/zip"
    assert UPLOAD_CONTENT_TYPES[".pdb"] == "text/plain"


@pytest.mark.parametrize(
    ("raw_reply", "expected"),
    [
        ("FINAL ANSWER: **1863**", "1863"),
        ("FINAL ANSWER: `1863`", "1863"),
        ("FINAL ANSWER: **`1863`**", "1863"),
        ("**FINAL ANSWER: 1863**", "1863"),
        ("FINAL ANSWER: *Paris*", "Paris"),
        ("FINAL ANSWER: __John, Paul__", "John, Paul"),
        ("FINAL ANSWER: 3,676", "3,676"),
        ("FINAL ANSWER: snake_case_name", "snake_case_name"),
    ],
)
def test_extract_final_answer_strips_markdown_wrappers_preserving_scorer_semantics(
    raw_reply: str, expected: str
) -> None:
    extracted = extract_final_answer(raw_reply)
    assert extracted == expected
    assert question_scorer(extracted, expected) is True


def _sample_provider() -> ProviderConfig:
    return ProviderConfig(
        name="openai",
        lane="openai",
        base_url=None,
        api_key="test-key",  # pragma: allowlist secret
        model="gpt-6-luna",
        budget_usd=10.0,
        price_in_per_1m=1.0,
        price_out_per_1m=4.0,
    )


def _sample_case() -> Case:
    return Case(
        id="gaia-curated-3",
        ticket="GAIA curated 3",
        prompt="In what year did the Metropolitan line open?",
        expected={"category": "L3", "gaia": {"ground_truth": "1863"}},
        tags=["gaia", "level:L3", "source:curated"],
        setup={"email": "gaia-test@evals.local", "conversation_id": "conv-gaia-1"},
    )


@respx.mock
async def test_dev_executor_transport_wires_real_usage_and_tool_calls() -> None:
    respx.post(f"{DEV_API_BASE}/api/v1/dev/users").mock(
        return_value=httpx.Response(201, json={"id": "u1"})
    )
    respx.post(f"{DEV_API_BASE}/api/v1/dev/seed").mock(
        return_value=httpx.Response(200, json={"pro": True})
    )
    executor_route = respx.post(f"{DEV_API_BASE}/api/v1/dev/executor").mock(
        return_value=httpx.Response(
            200,
            json={
                "user_id": "u1",
                "conversation_id": "conv-gaia-1",
                "thread_id": "executor_conv-gaia-1",
                "agent": "executor_agent",
                "message": "Found via search.\n\nFINAL ANSWER: **1863**",
                "converged": True,
                "usage": {
                    "input_tokens": 24_500,
                    "cached_tokens": 18_200,
                    "output_tokens": 410,
                    "reasoning_tokens": 95,
                    "cost_usd": 0.012345,
                    "llm_calls": 4,
                },
                "tool_calls": [
                    {
                        "name": "web_search_tool",
                        "args_preview": '{"query_text":"Metropolitan line open"}',
                        "failed": False,
                    },
                    {
                        "name": "fetch_webpages",
                        "args_preview": '{"urls":["https://example.com"]}',
                        "failed": True,
                    },
                ],
            },
        )
    )

    provider = _sample_provider()
    tracker = EvalCostTracker({"openai": provider}, max_usd=10.0)
    case = _sample_case()
    transport = DevExecutorTransport(dataset_available=False)

    with tracker.case_scope(case.id):
        run = await transport.run(case, MagicMock(spec=EvalConfig), tracker, provider)

    assert run.error is None
    sent_payload = json.loads(executor_route.calls.last.request.read())
    assert sent_payload["task"].startswith(CONTRACT_LINE)
    assert sent_payload["task"].endswith(FINAL_ANSWER_REMINDER)
    assert run.messages[0]["content"] == sent_payload["task"]
    assert run.tokens_in == 24_500
    assert run.tokens_out == 410
    assert tracker.case_totals(case.id) == (24_500, 410)
    assert _attribute_tokens(run, tracker, case.id) == TOKENS_METERED
    assert run.tool_calls == [
        {
            "name": "web_search_tool",
            "args": '{"query_text":"Metropolitan line open"}',
            "args_preview": '{"query_text":"Metropolitan line open"}',
            "failed": False,
        },
        {
            "name": "fetch_webpages",
            "args": '{"urls":["https://example.com"]}',
            "args_preview": '{"urls":["https://example.com"]}',
            "failed": True,
        },
    ]
    assert run.end_state is not None
    assert run.end_state["final_answer"] == "1863"
    assert run.end_state["wire"] == {
        "calls": 4,
        "failed": 0,
        "input": 24_500,
        "cached": 18_200,
        "written": 0,
        "output": 410,
        "reasoning": 95,
        "usd": 0.012345,
        "unpriced": [],
        "each": [],
    }
    usage_entry = next(item for item in run.raw if item.get("kind") == "usage")
    assert usage_entry["estimated"] is False
    assert usage_entry["cost_usd"] == 0.012345


@respx.mock
async def test_dev_executor_transport_falls_back_to_estimates_when_usage_absent() -> None:
    respx.post(f"{DEV_API_BASE}/api/v1/dev/users").mock(
        return_value=httpx.Response(201, json={"id": "u1"})
    )
    respx.post(f"{DEV_API_BASE}/api/v1/dev/seed").mock(
        return_value=httpx.Response(200, json={"pro": True})
    )
    respx.post(f"{DEV_API_BASE}/api/v1/dev/executor").mock(
        return_value=httpx.Response(
            200,
            json={
                "user_id": "u1",
                "conversation_id": "conv-gaia-1",
                "thread_id": "executor_conv-gaia-1",
                "agent": "executor_agent",
                "message": "FINAL ANSWER: 1863",
                "converged": True,
            },
        )
    )

    provider = _sample_provider()
    tracker = EvalCostTracker({"openai": provider}, max_usd=10.0)
    case = _sample_case()
    transport = DevExecutorTransport(dataset_available=False)

    with tracker.case_scope(case.id):
        run = await transport.run(case, MagicMock(spec=EvalConfig), tracker, provider)

    assert run.tool_calls == []
    assert tracker.case_totals(case.id) == (0, 0)
    assert _attribute_tokens(run, tracker, case.id) == TOKENS_ESTIMATED
    usage_entry = next(item for item in run.raw if item.get("kind") == "usage")
    assert usage_entry["estimated"] is True


@respx.mock
async def test_dev_executor_transport_includes_model_only_when_env_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    respx.post(f"{DEV_API_BASE}/api/v1/dev/users").mock(
        return_value=httpx.Response(201, json={"id": "u1"})
    )
    respx.post(f"{DEV_API_BASE}/api/v1/dev/seed").mock(
        return_value=httpx.Response(200, json={"pro": True})
    )
    executor_route = respx.post(f"{DEV_API_BASE}/api/v1/dev/executor").mock(
        return_value=httpx.Response(
            200,
            json={
                "user_id": "u1",
                "conversation_id": "conv-gaia-1",
                "thread_id": "executor_conv-gaia-1",
                "agent": "executor_agent",
                "message": "FINAL ANSWER: 1863",
                "converged": True,
            },
        )
    )

    provider = _sample_provider()
    case = _sample_case()
    transport = DevExecutorTransport(dataset_available=False)

    monkeypatch.delenv("GAIA_BENCH_MODEL", raising=False)
    tracker = EvalCostTracker({"openai": provider}, max_usd=10.0)
    with tracker.case_scope(case.id):
        await transport.run(case, MagicMock(spec=EvalConfig), tracker, provider)
    payload_without = json.loads(executor_route.calls.last.request.read())
    assert "model" not in payload_without

    monkeypatch.setenv("GAIA_BENCH_MODEL", "gpt-6.3-astra-high")
    with tracker.case_scope(case.id):
        await transport.run(case, MagicMock(spec=EvalConfig), tracker, provider)
    payload_with = json.loads(executor_route.calls.last.request.read())
    assert payload_with["model"] == "gpt-6.3-astra-high"


def test_gaia_bench_case_ids_filters_subset_preserving_order(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_rows: list[dict[str, object]] = [
        {"task_id": "t-l1-a", "Question": "Q1", "Level": 1, "Final answer": "1"},
        {"task_id": "t-l2-a", "Question": "Q2", "Level": 2, "Final answer": "2"},
        {"task_id": "t-l1-b", "Question": "Q3", "Level": 1, "Final answer": "3"},
        {"task_id": "t-l3-a", "Question": "Q4", "Level": 3, "Final answer": "4"},
    ]
    monkeypatch.setattr("scripts.evals.suites.gaia_bench._load_dataset_rows", lambda: fake_rows)

    monkeypatch.delenv("GAIA_BENCH_CASE_IDS", raising=False)
    all_cases = GaiaBenchSuite(MagicMock(spec=EvalConfig)).load_cases(MagicMock(spec=EvalConfig))
    assert [case.id for case in all_cases] == [
        "gaia-t-l1-a",
        "gaia-t-l2-a",
        "gaia-t-l3-a",
        "gaia-t-l1-b",
    ]

    monkeypatch.setenv("GAIA_BENCH_CASE_IDS", "t-l1-b, gaia-t-l2-a")
    filtered = GaiaBenchSuite(MagicMock(spec=EvalConfig)).load_cases(MagicMock(spec=EvalConfig))
    assert [case.id for case in filtered] == ["gaia-t-l2-a", "gaia-t-l1-b"]
    captured = capsys.readouterr().out
    assert "GAIA_BENCH_CASE_IDS filtered 4 -> 2" in captured
