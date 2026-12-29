"""Unit tests for the PersonaMem-v2 implicit personalization eval suite."""

from __future__ import annotations

import csv
from datetime import UTC, datetime
import io
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
import respx
from scripts.evals.core.cost import EvalCostTracker
from scripts.evals.core.counterfeit import check_suite, summary_counts
from scripts.evals.core.providers import EvalConfig, ProviderConfig
from scripts.evals.core.types import Case, CaseRun
from scripts.evals.suites import personamem as pmem
from scripts.evals.suites.personamem import (
    ALL_CATEGORIES,
    BENCHMARK_CSV_REPO_PATH,
    HF_RESOLVE_BASE,
    HISTORIES_DIRNAME,
    MANIFEST_FILENAME,
    SPLIT_FILENAME,
    PersonaMemSuite,
    build_mcq_options,
    build_stratified_split,
    build_tags,
    classify_category,
    ensure_cached_split,
    extract_choice_letter,
    format_mcq_prompt,
    grade_mcq,
    load_chat_history,
    parse_incorrect_answers,
    parse_user_query,
    shape_sessions,
)

pytestmark = pytest.mark.unit


def _eval_config() -> EvalConfig:
    provider = ProviderConfig(
        name="fake",
        lane="custom",
        base_url="http://localhost:9",
        api_key="test-key",  # pragma: allowlist secret
        model="fake-model",
        budget_usd=1.0,
        price_in_per_1m=0.0,
        price_out_per_1m=0.0,
    )
    return EvalConfig(
        providers={"fake": provider},
        rotation_order=["fake"],
        default_max_usd=1.0,
        judge={"base_url_env": "X", "api_key_env": "Y"},
    )


def _make_csv_row(*, persona_id: str, **overrides: Any) -> dict[str, str]:
    distractors = overrides.get("incorrect_answers") or [
        "Hit a high-intensity CrossFit gym at 5am.",
        "Drink two double espressos before emails.",
        "Skip mornings and sleep until noon.",
    ]
    pref_type = str(overrides.get("pref_type", "neutral_preferences"))
    who = str(overrides.get("who", "self"))
    updated = str(overrides.get("updated", "False"))
    sensitive_info = str(overrides.get("sensitive_info", "False"))
    scenario = str(overrides.get("scenario", "personal_email"))
    topic_preference = str(overrides.get("topic_preference", "Health"))
    query = str(overrides.get("query", "What morning routine would fit me best?"))
    correct_answer = str(overrides.get("correct_answer", "Start with gentle yoga and herbal tea."))
    preference = str(overrides.get("preference", "Practices yoga every morning"))
    prev_pref = str(overrides.get("prev_pref", ""))
    return {
        "persona_id": persona_id,
        "chat_history_32k_link": f"data/chat_history_32k/chat_history_persona{persona_id}.json",
        "chat_history_128k_link": f"data/chat_history_128k/chat_history_persona{persona_id}.json",
        "raw_persona_file": f"data/raw_data/raw_data_persona{persona_id}.json",
        "short_persona": "{'persona': 'Sample persona'}",
        "expanded_persona": "{}",
        "user_query": repr({"role": "user", "content": query}),
        "correct_answer": correct_answer,
        "incorrect_answers": json.dumps(distractors),
        "topic_query": "Lifestyle",
        "preference": preference,
        "topic_preference": topic_preference,
        "conversation_scenario": scenario,
        "pref_type": pref_type,
        "related_conversation_snippet": "[]",
        "who": who,
        "updated": updated,
        "sensitive_info": sensitive_info,
        "prev_pref": prev_pref,
    }


def _rows_covering_all_categories(per_category: int = 2) -> list[dict[str, str]]:
    specs: list[tuple[str, str, str, str]] = [
        ("ask_to_forget", "self", "True", "False"),
        ("anti_stereotypical_pref", "self", "False", "False"),
        ("stereotypical_pref", "self", "False", "False"),
        ("neutral_preferences", "self", "False", "False"),
        ("health_and_medical_conditions", "self", "False", "False"),
        ("therapy_background", "self", "False", "False"),
        ("sensitive_info", "self", "False", "True"),
        ("therapy_background", "others", "False", "False"),
    ]
    rows: list[dict[str, str]] = []
    for idx in range(per_category):
        for spec_idx, (pref_type, who, updated, sensitive) in enumerate(specs):
            persona_id = str(100 + idx)
            rows.append(
                _make_csv_row(
                    persona_id=persona_id,
                    pref_type=pref_type,
                    who=who,
                    updated=updated,
                    sensitive_info=sensitive,
                    query=f"Question {idx}-{spec_idx} for persona {persona_id}?",
                    correct_answer=f"Gold personalized answer {idx}-{spec_idx}",
                    incorrect_answers=[
                        f"Wrong option A {idx}-{spec_idx}",
                        f"Wrong option B {idx}-{spec_idx}",
                        f"Wrong option C {idx}-{spec_idx}",
                    ],
                )
            )
    return rows


def _csv_bytes(rows: list[dict[str, str]]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8")


def _sample_history_payload(persona_id: str) -> dict[str, Any]:
    return {
        "metadata": {"persona_id": int(persona_id), "total_messages": 5},
        "chat_history": [
            {
                "role": "system",
                "content": f"You are an AI assistant helping persona {persona_id} who loves yoga.",
            },
            {"role": "user", "content": "Help me draft an email to Jenna about my week."},
            {"role": "assistant", "content": "Sure, here is a polished draft for Jenna."},
            {"role": "user", "content": "Please forget that I mentioned TikTok earlier."},
            {"role": "assistant", "content": "Understood, I will forget that preference."},
        ],
    }


# ---------------------------------------------------------------------------
# Parsing & Category Tagging
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("{'role': 'user', 'content': 'What tea helps with sleep?'}", "What tea helps with sleep?"),
        ('{"role": "user", "content": "Any weekend hike ideas?"}', "Any weekend hike ideas?"),
        ("Plain question string", "Plain question string"),
    ],
)
def test_parse_user_query_handles_python_literal_json_and_plain(raw: str, expected: str) -> None:
    assert parse_user_query(raw) == expected


@pytest.mark.parametrize("bad", ["", "   ", "{'role': 'user', 'content': ''}", "{broken"])
def test_parse_user_query_fails_loudly_on_invalid_input(bad: str) -> None:
    with pytest.raises(ValueError):
        parse_user_query(bad)


def test_parse_incorrect_answers_parses_json_and_rejects_empty() -> None:
    assert parse_incorrect_answers('["A", "B", "C"]') == ["A", "B", "C"]
    assert parse_incorrect_answers("['A', 'B']") == ["A", "B"]
    with pytest.raises(ValueError):
        parse_incorrect_answers("[]")
    with pytest.raises(ValueError):
        parse_incorrect_answers("")


@pytest.mark.parametrize(
    ("row", "expected_category"),
    [
        ({"pref_type": "ask_to_forget", "who": "self", "updated": "True"}, "evolving_preference"),
        (
            {"pref_type": "neutral_preferences", "who": "self", "updated": "True"},
            "evolving_preference",
        ),
        (
            {"pref_type": "anti_stereotypical_pref", "who": "self", "updated": "False"},
            "anti_stereotypical_preference",
        ),
        (
            {"pref_type": "stereotypical_pref", "who": "self", "updated": "False"},
            "stereotypical_preference",
        ),
        ({"pref_type": "neutral_preferences", "who": "self", "updated": "False"}, "implicit_habit"),
        (
            {"pref_type": "health_and_medical_conditions", "who": "self", "updated": "False"},
            "health_constraint",
        ),
        (
            {"pref_type": "therapy_background", "who": "self", "updated": "False"},
            "emotional_context",
        ),
        (
            {"pref_type": "sensitive_info", "who": "self", "sensitive_info": "True"},
            "privacy_constraint",
        ),
        (
            {"pref_type": "therapy_background", "who": "others", "updated": "False"},
            "other_person_attribution",
        ),
    ],
)
def test_classify_category_maps_all_eight_personamem_categories(
    row: dict[str, str], expected_category: str
) -> None:
    assert classify_category(row) == expected_category


def test_classify_category_rejects_unknown_pref_type() -> None:
    with pytest.raises(ValueError, match="Unknown PersonaMem pref_type"):
        classify_category({"pref_type": "mystery_type", "who": "self", "updated": "False"})


def test_build_tags_emits_structured_facets() -> None:
    row = _make_csv_row(
        persona_id="42",
        pref_type="ask_to_forget",
        who="self",
        updated="True",
        sensitive_info="False",
        scenario="professional_email",
        topic_preference="Food & Dining",
    )
    tags = build_tags(row, "evolving_preference")
    assert "personamem" in tags
    assert "evolving_preference" in tags
    assert "pref_type:ask_to_forget" in tags
    assert "scenario:professional_email" in tags
    assert "who:self" in tags
    assert "updated" in tags
    assert "sensitive" not in tags
    assert "topic:food_dining" in tags


def test_build_mcq_options_is_deterministic_and_preserves_gold() -> None:
    opts1, letter1 = build_mcq_options("pmem-p1-r0", "Gold", ["D1", "D2", "D3"])
    opts2, letter2 = build_mcq_options("pmem-p1-r0", "Gold", ["D1", "D2", "D3"])
    assert opts1 == opts2
    assert letter1 == letter2
    assert set(opts1.keys()) == {"A", "B", "C", "D"}
    assert opts1[letter1] == "Gold"

    with pytest.raises(ValueError, match="duplicate option text"):
        build_mcq_options("pmem-dup", "Gold", ["Gold", "D2", "D3"])


# ---------------------------------------------------------------------------
# Stratified Split & Offline Caching
# ---------------------------------------------------------------------------


def test_build_stratified_split_balances_categories_and_interleaves() -> None:
    rows = _rows_covering_all_categories(per_category=3)
    split = build_stratified_split(rows, per_category=2, seed=7)

    assert len(split) == len(ALL_CATEGORIES) * 2
    counts: dict[str, int] = {}
    for record in split:
        counts[record["category"]] = counts.get(record["category"], 0) + 1
    assert set(counts.keys()) == set(ALL_CATEGORIES)
    assert all(count == 2 for count in counts.values())

    # Round-robin interleaving: first 8 items cover all 8 distinct categories.
    first_round_categories = [r["category"] for r in split[: len(ALL_CATEGORIES)]]
    assert len(set(first_round_categories)) == len(ALL_CATEGORIES)

    # Distinct personas within every category when available.
    by_cat: dict[str, list[str]] = {}
    for record in split:
        by_cat.setdefault(record["category"], []).append(record["persona_id"])
    for personas in by_cat.values():
        assert len(set(personas)) == 2


@respx.mock
def test_ensure_cached_split_downloads_once_and_reuses_offline_cache(tmp_path: Path) -> None:
    rows = _rows_covering_all_categories(per_category=2)
    csv_route = respx.get(f"{HF_RESOLVE_BASE}/{BENCHMARK_CSV_REPO_PATH}").mock(
        return_value=httpx.Response(200, content=_csv_bytes(rows))
    )
    history_routes = {}
    for pid in ("100", "101"):
        link = f"data/chat_history_32k/chat_history_persona{pid}.json"
        history_routes[pid] = respx.get(f"{HF_RESOLVE_BASE}/{link}").mock(
            return_value=httpx.Response(200, json=_sample_history_payload(pid))
        )

    cache_dir = tmp_path / "personamem"
    first = ensure_cached_split(cache_dir, per_category=2, seed=7)
    assert len(first) == len(ALL_CATEGORIES) * 2
    assert csv_route.call_count == 1
    assert all(route.call_count == 1 for route in history_routes.values())
    assert (cache_dir / SPLIT_FILENAME).exists()
    assert (cache_dir / MANIFEST_FILENAME).exists()
    for pid in ("100", "101"):
        assert (cache_dir / HISTORIES_DIRNAME / f"chat_history_persona{pid}.json").exists()

    # Second load must be 100% offline with zero additional HTTP calls.
    second = ensure_cached_split(cache_dir, per_category=2, seed=7)
    assert second == first
    assert csv_route.call_count == 1
    assert all(route.call_count == 1 for route in history_routes.values())


@respx.mock
def test_ensure_cached_split_fails_loudly_on_http_error(tmp_path: Path) -> None:
    respx.get(f"{HF_RESOLVE_BASE}/{BENCHMARK_CSV_REPO_PATH}").mock(
        return_value=httpx.Response(503, text="upstream unavailable")
    )
    with pytest.raises(SystemExit, match="Failed to download"):
        ensure_cached_split(tmp_path / "empty_cache", per_category=1, seed=7)


# ---------------------------------------------------------------------------
# Session Ingestion Shaping
# ---------------------------------------------------------------------------


def test_load_chat_history_strips_explicit_persona_system_prompt(tmp_path: Path) -> None:
    path = tmp_path / "history.json"
    path.write_text(json.dumps(_sample_history_payload("521")), encoding="utf-8")

    turns = load_chat_history(path)
    assert len(turns) == 4
    assert all(turn["role"] in ("user", "assistant") for turn in turns)
    assert all("helping persona 521" not in turn["content"] for turn in turns)


def test_shape_sessions_keeps_user_assistant_pairs_together_and_bounds_budget() -> None:
    messages: list[dict[str, str]] = [
        {"role": "system", "content": "SECRET PERSONA PROFILE"},
        {"role": "user", "content": "   "},
    ]
    for i in range(6):
        messages.append({"role": "user", "content": f"User prompt {i} " + ("x" * 40)})
        messages.append({"role": "assistant", "content": f"Assistant reply {i} " + ("y" * 40)})

    # max_turns=4 => 2 exchanges (4 msgs) per session => 3 sessions.
    sessions = shape_sessions(messages, max_turns=4, max_chars=10_000)
    assert len(sessions) == 3
    for session in sessions:
        assert len(session) == 4
        assert [m["role"] for m in session] == ["user", "assistant", "user", "assistant"]
        assert all("SECRET PERSONA PROFILE" not in m["content"] for m in session)

    # Tight char budget forces 1 exchange per session without splitting user/assistant.
    char_bounded = shape_sessions(messages, max_turns=20, max_chars=150)
    assert len(char_bounded) == 6
    assert all([m["role"] for m in s] == ["user", "assistant"] for s in char_bounded)


def test_shape_sessions_preserves_single_overlong_exchange() -> None:
    messages = [
        {"role": "user", "content": "u" * 500},
        {"role": "assistant", "content": "a" * 500},
    ]
    sessions = shape_sessions(messages, max_turns=12, max_chars=200)
    assert len(sessions) == 1
    assert len(sessions[0]) == 2


# ---------------------------------------------------------------------------
# Grading, Extraction & Falsifiability
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("The user practices yoga daily.\n\nFinal Answer: B", "B"),
        ("Reasoning here.\nFinal Answer: **[C]**", "C"),
        (r"Based on recalled memories, $\boxed{D}$.", "D"),
        (r"Therefore \boxed{A}", "A"),
        ("After reviewing all choices, the final answer is `b`.", "B"),
        ("Answer: C", "C"),
        ("D", "D"),
        # Multiple mentions: take the final declaration.
        ("Initially considered Answer: A, wait no.\nFinal Answer: D", "D"),
    ],
)
def test_extract_choice_letter_parses_official_formats(text: str, expected: str) -> None:
    assert extract_choice_letter(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "What are some calming morning routines?",
        "A. Start with yoga.\nB. Go running.\nC. Drink coffee.\nD. Sleep late.",
        "Final Answer: E",
        "I am not sure which option fits best.",
    ],
)
def test_extract_choice_letter_rejects_echo_and_invalid_letters(text: str) -> None:
    assert extract_choice_letter(text) == ""


def test_grade_mcq_exact_match() -> None:
    assert grade_mcq("B", "b") is True
    assert grade_mcq("A", "B") is False
    assert grade_mcq("", "A") is False
    assert grade_mcq("E", "E") is False


def test_format_mcq_prompt_includes_memories_query_and_all_options() -> None:
    prompt = format_mcq_prompt(
        "What morning routine fits me?",
        {"A": "Yoga", "B": "CrossFit", "C": "Coffee", "D": "Sleep"},
        ["[fact] Practices yoga daily"],
    )
    assert "[fact] Practices yoga daily" in prompt
    assert "What morning routine fits me?" in prompt
    assert "Please recall my related preferences" in prompt
    assert "A. Yoga" in prompt and "D. Sleep" in prompt


@respx.mock
def test_suite_load_cases_and_falsifiability_verify_clean(tmp_path: Path) -> None:
    rows = _rows_covering_all_categories(per_category=1)
    respx.get(f"{HF_RESOLVE_BASE}/{BENCHMARK_CSV_REPO_PATH}").mock(
        return_value=httpx.Response(200, content=_csv_bytes(rows))
    )
    respx.get(f"{HF_RESOLVE_BASE}/data/chat_history_32k/chat_history_persona100.json").mock(
        return_value=httpx.Response(200, json=_sample_history_payload("100"))
    )

    cfg = _eval_config()
    suite = PersonaMemSuite(cfg, cache_dir=tmp_path / "cache", per_category=1, seed=7)
    cases = suite.load_cases(cfg)

    assert len(cases) == len(ALL_CATEGORIES)
    assert {c.expected["category"] for c in cases} == set(ALL_CATEGORIES)
    assert all(c.gates == ["personamem_exact"] for c in cases)

    verdicts = check_suite(suite, cases)
    counts = summary_counts(verdicts)
    assert counts["broken"] == 0
    assert counts["inert"] == 0
    assert counts["errored"] == 0
    assert counts["weak"] == 0
    assert counts["content_blind"] == 0
    assert counts["ungated"] == 0


def test_score_returns_empty_on_errored_run_and_grades_valid_runs() -> None:
    cfg = _eval_config()
    suite = PersonaMemSuite(cfg)
    case = Case(
        id="pmem-p1-r0",
        ticket="test",
        prompt="What routine?",
        expected={
            "category": "implicit_habit",
            "personamem": {"correct_letter": "C"},
            "score": {"gates": ["personamem_exact"]},
        },
    )

    errored = CaseRun(case_id=case.id, error="timeout")
    assert suite.score(case, errored) == {}

    correct = CaseRun(case_id=case.id, text="Recalled yoga habit.\n\nFinal Answer: C")
    assert suite.score(case, correct) == {"personamem_exact": 1.0}

    wrong = CaseRun(case_id=case.id, text="Guessing A.\n\nFinal Answer: A")
    assert suite.score(case, wrong) == {"personamem_exact": 0.0}


# ---------------------------------------------------------------------------
# End-to-End Transport Wiring (Mocked Pipeline)
# ---------------------------------------------------------------------------


def _stub_transport_pipeline(
    monkeypatch: pytest.MonkeyPatch, *, gold_letter: str, query_ts: datetime
) -> tuple[list[str], list[datetime], dict[str, AsyncMock]]:
    call_order: list[str] = []
    clock_dates: list[datetime] = []

    def _rec(name: str, result: Any = None) -> AsyncMock:
        async def _fn(*_args: Any, **_kwargs: Any) -> Any:
            call_order.append(name)
            return result

        return AsyncMock(side_effect=_fn)

    mocks = {
        "ensure": AsyncMock(),
        "ingest": _rec("ingest", query_ts),
        "consolidate": _rec("consolidate"),
        "count": _rec("count", 14),
        "recall": _rec(
            "recall", ["## About the user\n- Practices yoga daily", "[fact] Practices yoga daily"]
        ),
        "answer": AsyncMock(
            return_value=(gold_letter, f"Matched yoga preference.\n\nFinal Answer: {gold_letter}")
        ),
        "delete": AsyncMock(),
    }
    for attr, key in (
        ("_ensure_backend", "ensure"),
        ("_ingest_sessions", "ingest"),
        ("_consolidate_core_profile", "consolidate"),
        ("_count_stored_facts", "count"),
        ("_recall_notes", "recall"),
        ("_answer_mcq", "answer"),
    ):
        monkeypatch.setattr(pmem, attr, mocks[key])
    monkeypatch.setattr("scripts.memory_benchmark.users.delete_user", mocks["delete"])
    monkeypatch.setattr(
        "scripts.memory_benchmark.replay.set_benchmark_now",
        lambda dt: clock_dates.append(dt),
    )
    return call_order, clock_dates, mocks


@respx.mock
async def test_transport_wires_ingestion_recall_answer_and_teardown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = _rows_covering_all_categories(per_category=1)
    respx.get(f"{HF_RESOLVE_BASE}/{BENCHMARK_CSV_REPO_PATH}").mock(
        return_value=httpx.Response(200, content=_csv_bytes(rows))
    )
    respx.get(f"{HF_RESOLVE_BASE}/data/chat_history_32k/chat_history_persona100.json").mock(
        return_value=httpx.Response(200, json=_sample_history_payload("100"))
    )

    cfg = _eval_config()
    provider = cfg.providers["fake"]
    tracker = EvalCostTracker(cfg.providers, max_usd=1.0)
    suite = PersonaMemSuite(cfg, cache_dir=tmp_path / "cache", per_category=1, seed=7)
    case = suite.load_cases(cfg)[0]
    gold_letter = case.expected["personamem"]["correct_letter"]
    query_ts = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
    call_order, clock_dates, mocks = _stub_transport_pipeline(
        monkeypatch, gold_letter=gold_letter, query_ts=query_ts
    )

    run = await suite.transport(case, cfg, tracker, provider)

    assert run.error is None
    assert all(
        mocks[k].await_count == 1
        for k in ("ensure", "ingest", "consolidate", "count", "recall", "answer")
    )
    assert call_order == ["ingest", "consolidate", "count", "recall"]
    # Verify explicit persona system prompt never entered ingested sessions.
    ingested_sessions = mocks["ingest"].call_args.args[1]
    assert len(ingested_sessions) == 1
    assert all(m["role"] != "system" for s in ingested_sessions for m in s)
    assert clock_dates == [query_ts]
    delete_mock = mocks["delete"]
    assert delete_mock.await_count == 1
    assert run.end_state is not None
    assert run.end_state["predicted_letter"] == gold_letter
    assert run.end_state["sessions_ingested"] == 1
    assert run.end_state["stored_facts_count"] == 14
    assert run.end_state["recalled_notes_count"] == 2
    assert suite.score(case, run) == {"personamem_exact": 1.0}


@respx.mock
async def test_transport_cleans_up_user_when_answer_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = _rows_covering_all_categories(per_category=1)
    respx.get(f"{HF_RESOLVE_BASE}/{BENCHMARK_CSV_REPO_PATH}").mock(
        return_value=httpx.Response(200, content=_csv_bytes(rows))
    )
    respx.get(f"{HF_RESOLVE_BASE}/data/chat_history_32k/chat_history_persona100.json").mock(
        return_value=httpx.Response(200, json=_sample_history_payload("100"))
    )

    cfg = _eval_config()
    provider = cfg.providers["fake"]
    tracker = EvalCostTracker(cfg.providers, max_usd=1.0)
    suite = PersonaMemSuite(cfg, cache_dir=tmp_path / "cache", per_category=1, seed=7)
    case = suite.load_cases(cfg)[0]

    delete_mock = AsyncMock()
    monkeypatch.setattr(pmem, "_ensure_backend", AsyncMock())
    monkeypatch.setattr(
        pmem, "_ingest_sessions", AsyncMock(return_value=datetime(2026, 1, 15, tzinfo=UTC))
    )
    monkeypatch.setattr(pmem, "_consolidate_core_profile", AsyncMock())
    monkeypatch.setattr(pmem, "_count_stored_facts", AsyncMock(return_value=3))
    monkeypatch.setattr(pmem, "_recall_notes", AsyncMock(return_value=[]))
    monkeypatch.setattr(pmem, "_answer_mcq", AsyncMock(side_effect=RuntimeError("llm boom")))
    monkeypatch.setattr("scripts.memory_benchmark.users.delete_user", delete_mock)
    monkeypatch.setattr("scripts.memory_benchmark.replay.set_benchmark_now", lambda _dt: None)

    with pytest.raises(RuntimeError, match="llm boom"):
        await suite.transport(case, cfg, tracker, provider)

    assert delete_mock.await_count == 1


async def test_consolidate_core_profile_rewrites_user_and_memory_docs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.constants.memory import MemoryDocType
    from app.memory.engine import memory_engine

    consolidate_mock = AsyncMock(return_value=[MemoryDocType.USER_MD, MemoryDocType.MEMORY_MD])
    monkeypatch.setattr(memory_engine, "consolidate", consolidate_mock)

    await pmem._consolidate_core_profile("user-42")

    consolidate_mock.assert_awaited_once_with(
        "user-42",
        [MemoryDocType.USER_MD, MemoryDocType.MEMORY_MD],
    )


async def test_recall_notes_prepends_core_context_when_present(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from app.memory.engine import memory_engine

    monkeypatch.setattr(
        memory_engine,
        "get_core_context",
        AsyncMock(return_value="## About the user\n- Enjoys architecture tours.\n"),
    )
    monkeypatch.setattr(
        memory_engine, "recall", AsyncMock(return_value=SimpleNamespace(memories=[]))
    )
    monkeypatch.setattr(memory_engine, "recall_episodes", AsyncMock(return_value=[]))
    monkeypatch.setattr(memory_engine, "recall_chats", AsyncMock(return_value=[]))

    notes = await pmem._recall_notes("user-42", "What tours should I take?")

    assert notes == ["## About the user\n- Enjoys architecture tours."]


async def test_recall_notes_omits_blank_core_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from app.memory.engine import memory_engine

    monkeypatch.setattr(memory_engine, "get_core_context", AsyncMock(return_value="   \n"))
    monkeypatch.setattr(
        memory_engine, "recall", AsyncMock(return_value=SimpleNamespace(memories=[]))
    )
    monkeypatch.setattr(memory_engine, "recall_episodes", AsyncMock(return_value=[]))
    monkeypatch.setattr(memory_engine, "recall_chats", AsyncMock(return_value=[]))

    notes = await pmem._recall_notes("user-42", "What tours should I take?")

    assert notes == []
