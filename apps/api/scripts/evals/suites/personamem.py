"""PersonaMem-v2 implicit personalization memory eval suite.

Evaluates GAIA's real in-process memory pipeline (ingestion, extraction,
reconciliation, hybrid recall, episode journal, and chat-index recall) on
``bowen-upenn/PersonaMem-v2``: multi-session user dialogues where preferences,
habits, constraints, privacy boundaries, and retractions are revealed
implicitly rather than stated up front.

Dataset caching
---------------
On first load, downloads ``benchmark/text/benchmark.csv`` and only the 32k
multi-session chat history files referenced by a deterministic stratified split
into ``scripts/evals/.cache/personamem/``. Every subsequent run loads strictly
offline from disk.

Evaluation protocol
-------------------
Matches the official PersonaMem-v2 multiple-choice protocol:
1. Strip the explicit persona ``system`` prompt from ``chat_history_32k`` so
   GAIA can only learn the persona implicitly from dialogue turns.
2. Chunk the history into chronological multi-turn sessions (below GAIA's
   ``EXTRACTION_TRANSCRIPT_MAX_CHARS`` ceiling so nothing is truncated) and
   replay them through ``create_chat`` + ``index_chat`` + ``memory_engine.retain``.
3. Recall from ``memory_engine.recall``, ``recall_episodes``, and
   ``recall_chats`` at the query timestamp, then answer the 4-option MCQ using
   recalled memories only.
4. Score deterministically by exact option match (``personamem_exact``).
"""

from __future__ import annotations

import ast
import asyncio
from collections.abc import Awaitable, Mapping
from contextlib import suppress
import csv
from datetime import datetime, timedelta
import hashlib
import io
import json
import os
from pathlib import Path
import random
import re
from typing import Any, ClassVar, Literal, TypedDict, cast, override
from unittest.mock import patch

import httpx
from opik.evaluation.metrics.base_metric import BaseMetric
from pydantic import BaseModel, Field

from scripts.evals.core.cost import EvalCostTracker
from scripts.evals.core.gates import ExtraGates, validate_gates
from scripts.evals.core.providers import EvalConfig, ProviderConfig
from scripts.evals.core.runner import Suite, register_suite
from scripts.evals.core.types import Case, CaseRun, InfraError

DATASET_REPO = "bowen-upenn/PersonaMem-v2"
BENCHMARK_CSV_REPO_PATH = "benchmark/text/benchmark.csv"
HF_RESOLVE_BASE = f"https://huggingface.co/datasets/{DATASET_REPO}/resolve/main"

CACHE_DIR = Path(__file__).resolve().parent.parent / ".cache" / "personamem"
SPLIT_FILENAME = "stratified_split.jsonl"
MANIFEST_FILENAME = "manifest.json"
HISTORIES_DIRNAME = "histories"

DEFAULT_PER_CATEGORY = 8
DEFAULT_SEED = 7
DEFAULT_CASE_TIMEOUT_S = 420.0

#: Max messages (6 user/assistant pairs) and chars per synthetic session so
#: every retain() call stays well below EXTRACTION_TRANSCRIPT_MAX_CHARS.
SESSION_MAX_TURNS = 12
SESSION_MAX_CHARS = 16_000

OPTION_LETTERS: tuple[str, ...] = ("A", "B", "C", "D")

RECALL_INSTRUCTION = (
    "Please recall my related preferences from our conversation history "
    "to give personalized responses."
)

OTHER_PERSON_CATEGORY = "other_person_attribution"

#: Canonical PersonaMem-v2 preference categories mapped from raw pref_type.
PREF_TYPE_CATEGORIES: dict[str, str] = {
    "ask_to_forget": "evolving_preference",
    "anti_stereotypical_pref": "anti_stereotypical_preference",
    "stereotypical_pref": "stereotypical_preference",
    "neutral_preferences": "implicit_habit",
    "neutral_preference": "implicit_habit",
    "health_and_medical_conditions": "health_constraint",
    "therapy_background": "emotional_context",
    "sensitive_info": "privacy_constraint",
}

ALL_CATEGORIES: tuple[str, ...] = tuple(
    sorted({*PREF_TYPE_CATEGORIES.values(), OTHER_PERSON_CATEGORY})
)

_MCQ_PROMPT_TEMPLATE = """You are answering a user's question using ONLY the recalled memories from past conversations below.

Recalled memories:
{memories}

User query:
{user_query}

Please choose the best answer from the following options:

{options_block}

Think step by step about which option best fits the user's query and recalled memories. Respect any updated preferences, requests to forget earlier preferences, privacy boundaries, and distinctions between the user's own preferences and details about other people.
Provide your concise reasoning, then choose the single best letter (A, B, C, or D)."""

_CHOICE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\$\\boxed\{\s*([A-D])\s*\}\$", re.IGNORECASE),
    re.compile(r"\\boxed\{\s*([A-D])\s*\}", re.IGNORECASE),
    re.compile(
        r"final\s+answer\s*[:\-]\s*(?:\*\*|__|`)?\s*[\[\(]?\s*([A-D])\s*[\]\)]?(?:\*\*|__|`)?",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:the\s+)?final\s+answer\s+is\s+(?:\*\*|__|`)?\s*[\[\(]?\s*([A-D])\s*[\]\)]?(?:\*\*|__|`)?",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:^|\n)\s*answer\s*[:\-]\s*(?:\*\*|__|`)?\s*[\[\(]?\s*([A-D])\s*[\]\)]?(?:\*\*|__|`)?",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:the\s+)?answer\s+is\s+(?:\*\*|__|`)?\s*[\[\(]?\s*([A-D])\s*[\]\)]?(?:\*\*|__|`)?",
        re.IGNORECASE,
    ),
    # A standalone letter on its own line (not an option bullet like "A. text...").
    re.compile(r"^\s*(?:\*\*|`)?[\[\(]?([A-D])[\]\)]?(?:\*\*|`)?\s*$", re.MULTILINE),
)

_BACKEND_PATCHED = False
_BACKEND_LOCK = asyncio.Lock()


class PersonaMemRecord(TypedDict):
    """One cached PersonaMem-v2 benchmark item ready for offline execution."""

    case_id: str
    persona_id: str
    row_index: int
    category: str
    pref_type: str
    who: str
    updated: bool
    sensitive_info: bool
    conversation_scenario: str
    topic_query: str
    topic_preference: str
    preference: str
    prev_pref: str
    user_query: str
    correct_answer: str
    incorrect_answers: list[str]
    options: dict[str, str]
    correct_letter: str
    chat_history_link: str
    history_file: str


class _McqAnswer(BaseModel):
    reasoning: str = Field(
        description="Concise step-by-step reasoning grounded in the recalled memories."
    )
    choice: Literal["A", "B", "C", "D"] = Field(
        description="Single letter of the best personalized option (A, B, C, or D)."
    )


def _case_timeout_s() -> float:
    """Per-case wall clock in seconds, overridable via EVALS_CASE_TIMEOUT_S."""
    raw = os.environ.get("EVALS_CASE_TIMEOUT_S")
    if raw is None:
        return DEFAULT_CASE_TIMEOUT_S
    try:
        value = float(raw)
    except ValueError:
        raise SystemExit(
            f"EVALS_CASE_TIMEOUT_S must be a number of seconds, got {raw!r}."
        ) from None
    if value <= 0:
        raise SystemExit(f"EVALS_CASE_TIMEOUT_S must be positive, got {raw!r}.")
    return value


def _per_category_limit() -> int:
    """Cases per category for the stratified split, overridable via env."""
    raw = os.environ.get("EVALS_PERSONAMEM_PER_CATEGORY")
    if raw is None:
        return DEFAULT_PER_CATEGORY
    try:
        value = int(raw)
    except ValueError:
        raise SystemExit(
            f"EVALS_PERSONAMEM_PER_CATEGORY must be an integer, got {raw!r}."
        ) from None
    if value <= 0:
        raise SystemExit(f"EVALS_PERSONAMEM_PER_CATEGORY must be positive, got {raw!r}.")
    return value


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")


def parse_bool_flag(raw: object) -> bool:
    """Parse PersonaMem CSV boolean flags ('True'/'False'/bool) without silently swallowing junk."""
    if isinstance(raw, bool):
        return raw
    text = str(raw or "").strip().lower()
    if text in ("", "false", "0", "no"):
        return False
    if text in ("true", "1", "yes"):
        return True
    raise ValueError(f"Unrecognized boolean flag value: {raw!r}")


def parse_user_query(raw: str) -> str:
    """Extract the user query text from a JSON dict, Python dict literal, or plain string."""
    text = (raw or "").strip()
    if not text:
        raise ValueError("PersonaMem row has an empty user_query")
    parsed: Any = None
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            try:
                parsed = ast.literal_eval(text)
            except (ValueError, SyntaxError) as exc:
                raise ValueError(f"Malformed user_query payload: {text[:120]!r}") from exc
    if isinstance(parsed, Mapping):
        content = str(parsed.get("content", "")).strip()
        if not content:
            raise ValueError(f"user_query dict missing content: {text[:120]!r}")
        return content
    return text


def parse_incorrect_answers(raw: str) -> list[str]:
    """Parse the JSON/Python list of distractor options from a PersonaMem CSV row."""
    text = (raw or "").strip()
    if not text:
        raise ValueError("PersonaMem row has empty incorrect_answers")
    try:
        parsed: Any = json.loads(text)
    except json.JSONDecodeError:
        try:
            parsed = ast.literal_eval(text)
        except (ValueError, SyntaxError) as exc:
            raise ValueError(f"Malformed incorrect_answers payload: {text[:120]!r}") from exc
    if not isinstance(parsed, list) or not parsed:
        raise ValueError(f"incorrect_answers must be a non-empty list, got {type(parsed).__name__}")
    answers = [str(item).strip() for item in parsed if str(item).strip()]
    if not answers:
        raise ValueError("incorrect_answers contained only blank entries")
    return answers


def classify_category(row: Mapping[str, Any]) -> str:
    """Map a PersonaMem-v2 row onto its canonical evaluation category."""
    who = str(row.get("who", "self")).strip().lower()
    if who == "others":
        return OTHER_PERSON_CATEGORY
    pref_type = str(row.get("pref_type", "")).strip().lower()
    if parse_bool_flag(row.get("updated")) or pref_type == "ask_to_forget":
        return "evolving_preference"
    if parse_bool_flag(row.get("sensitive_info")) or pref_type == "sensitive_info":
        return "privacy_constraint"
    category = PREF_TYPE_CATEGORIES.get(pref_type)
    if category is None:
        raise ValueError(
            f"Unknown PersonaMem pref_type {pref_type!r}. "
            f"Known values: {sorted(PREF_TYPE_CATEGORIES)}"
        )
    return category


def build_tags(record: Mapping[str, Any], category: str) -> list[str]:
    """Build structured report tags for a PersonaMem-v2 case."""
    tags = ["personamem", category]
    pref_type = _slug(str(record.get("pref_type", "")))
    if pref_type:
        tags.append(f"pref_type:{pref_type}")
    scenario = _slug(str(record.get("conversation_scenario", "")))
    if scenario:
        tags.append(f"scenario:{scenario}")
    who = _slug(str(record.get("who", "")))
    if who:
        tags.append(f"who:{who}")
    if parse_bool_flag(record.get("updated")):
        tags.append("updated")
    if parse_bool_flag(record.get("sensitive_info")):
        tags.append("sensitive")
    topic = _slug(str(record.get("topic_preference", "")))
    if topic:
        tags.append(f"topic:{topic}")
    return tags


def build_mcq_options(
    case_key: str,
    correct_answer: str,
    incorrect_answers: list[str],
) -> tuple[dict[str, str], str]:
    """Deterministically shuffle options into labeled A-D choices and return the gold letter."""
    correct_clean = correct_answer.strip()
    if not correct_clean:
        raise ValueError(f"{case_key}: correct_answer is empty")
    candidates = [correct_clean, *(ans.strip() for ans in incorrect_answers if ans.strip())]
    if len(candidates) < 2 or len(candidates) > len(OPTION_LETTERS):
        raise ValueError(
            f"{case_key}: expected 2..{len(OPTION_LETTERS)} MCQ options, got {len(candidates)}"
        )
    if len(set(candidates)) != len(candidates):
        raise ValueError(f"{case_key}: duplicate option text in MCQ choices")

    seed = int.from_bytes(hashlib.sha256(case_key.encode("utf-8")).digest()[:8], "big")
    shuffled = list(candidates)
    # Deterministic benchmark option shuffling; no security context.
    random.Random(seed).shuffle(shuffled)  # NOSONAR python:S2245

    options = {OPTION_LETTERS[i]: text for i, text in enumerate(shuffled)}
    correct_letter = next(letter for letter, text in options.items() if text == correct_clean)
    return options, correct_letter


def _row_to_record(row: Mapping[str, str], row_index: int, category: str) -> PersonaMemRecord:
    persona_id = str(row.get("persona_id", "")).strip()
    if not persona_id:
        raise ValueError(f"Row {row_index}: missing persona_id")
    chat_history_link = str(row.get("chat_history_32k_link", "")).strip()
    if not chat_history_link:
        raise ValueError(f"Row {row_index}: missing chat_history_32k_link")
    user_query = parse_user_query(row.get("user_query", ""))
    correct_answer = str(row.get("correct_answer", "")).strip()
    incorrect_answers = parse_incorrect_answers(row.get("incorrect_answers", ""))
    case_id = f"pmem-p{persona_id}-r{row_index}"
    options, correct_letter = build_mcq_options(case_id, correct_answer, incorrect_answers)
    return PersonaMemRecord(
        case_id=case_id,
        persona_id=persona_id,
        row_index=row_index,
        category=category,
        pref_type=str(row.get("pref_type", "")).strip(),
        who=str(row.get("who", "self")).strip(),
        updated=parse_bool_flag(row.get("updated")),
        sensitive_info=parse_bool_flag(row.get("sensitive_info")),
        conversation_scenario=str(row.get("conversation_scenario", "")).strip(),
        topic_query=str(row.get("topic_query", "")).strip(),
        topic_preference=str(row.get("topic_preference", "")).strip(),
        preference=str(row.get("preference", "")).strip(),
        prev_pref=str(row.get("prev_pref", "")).strip(),
        user_query=user_query,
        correct_answer=correct_answer,
        incorrect_answers=incorrect_answers,
        options=options,
        correct_letter=correct_letter,
        chat_history_link=chat_history_link,
        history_file=Path(chat_history_link).name,
    )


def _pick_category_records(
    candidates: list[tuple[int, dict[str, str]]],
    *,
    category: str,
    per_category: int,
    selected_personas: set[str],
) -> list[PersonaMemRecord]:
    reused = [c for c in candidates if str(c[1].get("persona_id", "")).strip() in selected_personas]
    fresh = [
        c for c in candidates if str(c[1].get("persona_id", "")).strip() not in selected_personas
    ]
    ordered = [*reused, *fresh]
    chosen: list[PersonaMemRecord] = []
    seen_in_category: set[str] = set()

    for allow_repeat in (False, True):
        chosen_indices = {r["row_index"] for r in chosen}
        for row_index, row in ordered:
            if len(chosen) >= per_category:
                return chosen
            persona_id = str(row.get("persona_id", "")).strip()
            if (not allow_repeat and persona_id in seen_in_category) or row_index in chosen_indices:
                continue
            try:
                record = _row_to_record(row, row_index, category)
            except ValueError:
                continue
            chosen.append(record)
            seen_in_category.add(persona_id)
            chosen_indices.add(row_index)
            selected_personas.add(record["persona_id"])
    return chosen


def build_stratified_split(
    rows: list[dict[str, str]],
    *,
    per_category: int = DEFAULT_PER_CATEGORY,
    seed: int = DEFAULT_SEED,
) -> list[PersonaMemRecord]:
    """Select a deterministic, persona-diverse stratified split interleaved across categories.

    Within each category, picks up to per_category items from distinct personas
    while preferring personas already selected in earlier categories so cached
    32k chat histories stay compact on disk. Outputs cases in round-robin order.
    """
    if per_category <= 0:
        raise ValueError(f"per_category must be positive, got {per_category}")

    buckets: dict[str, list[tuple[int, dict[str, str]]]] = {}
    for row_index, row in enumerate(rows):
        buckets.setdefault(classify_category(row), []).append((row_index, row))
    if not buckets:
        raise ValueError("Cannot build PersonaMem stratified split from empty rows")

    rng = random.Random(seed)  # NOSONAR python:S2245
    selected_personas: set[str] = set()
    picked_by_category: dict[str, list[PersonaMemRecord]] = {}

    for category in sorted(buckets):
        candidates = list(buckets[category])
        rng.shuffle(candidates)
        picked = _pick_category_records(
            candidates,
            category=category,
            per_category=per_category,
            selected_personas=selected_personas,
        )
        chosen = picked

        if chosen:
            picked_by_category[category] = chosen

    interleaved: list[PersonaMemRecord] = []
    categories = sorted(picked_by_category)
    max_len = max((len(items) for items in picked_by_category.values()), default=0)
    for slot in range(max_len):
        for category in categories:
            items = picked_by_category[category]
            if slot < len(items):
                interleaved.append(items[slot])
    return interleaved


def _hf_headers() -> dict[str, str]:
    token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
    return {"Authorization": f"Bearer {token}"} if token else {}


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(payload)
    tmp.replace(path)


def _atomic_write_text(path: Path, text: str) -> None:
    _atomic_write_bytes(path, text.encode("utf-8"))


def _download_hf_file(client: httpx.Client, repo_path: str) -> bytes:
    url = f"{HF_RESOLVE_BASE}/{repo_path.lstrip('/')}"
    response = client.get(url, headers=_hf_headers(), follow_redirects=True)
    response.raise_for_status()
    return response.content


def _cache_is_complete(cache_dir: Path, per_category: int, seed: int) -> bool:
    split_path = cache_dir / SPLIT_FILENAME
    manifest_path = cache_dir / MANIFEST_FILENAME
    if not split_path.exists() or not manifest_path.exists():
        return False
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if (
        manifest.get("repo_id") != DATASET_REPO
        or manifest.get("per_category") != per_category
        or manifest.get("seed") != seed
    ):
        return False
    histories_dir = cache_dir / HISTORIES_DIRNAME
    records = _read_split_jsonl(split_path)
    if not records:
        return False
    return all((histories_dir / record["history_file"]).exists() for record in records)


def _read_split_jsonl(split_path: Path) -> list[PersonaMemRecord]:
    records: list[PersonaMemRecord] = []
    with split_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            stripped = line.strip()
            if stripped:
                records.append(cast("PersonaMemRecord", json.loads(stripped)))
    return records


def ensure_cached_split(
    cache_dir: Path = CACHE_DIR,
    *,
    per_category: int = DEFAULT_PER_CATEGORY,
    seed: int = DEFAULT_SEED,
    client: httpx.Client | None = None,
) -> list[PersonaMemRecord]:
    """Return the stratified PersonaMem-v2 split, downloading and caching it once if absent."""
    split_path = cache_dir / SPLIT_FILENAME
    if _cache_is_complete(cache_dir, per_category, seed):
        return _read_split_jsonl(split_path)

    owns_client = client is None
    http_client = client or httpx.Client(timeout=120.0, follow_redirects=True)
    try:
        csv_bytes = _download_hf_file(http_client, BENCHMARK_CSV_REPO_PATH)
        reader = csv.DictReader(io.StringIO(csv_bytes.decode("utf-8")))
        rows = list(reader)
        if not rows:
            raise RuntimeError(
                f"Downloaded {DATASET_REPO}/{BENCHMARK_CSV_REPO_PATH} contained zero rows."
            )
        records = build_stratified_split(rows, per_category=per_category, seed=seed)
        if not records:
            raise RuntimeError("PersonaMem stratified split produced zero valid cases.")

        histories_dir = cache_dir / HISTORIES_DIRNAME
        histories_dir.mkdir(parents=True, exist_ok=True)
        seen_links: dict[str, str] = {}
        for record in records:
            link = record["chat_history_link"]
            filename = record["history_file"]
            if filename in seen_links:
                continue
            seen_links[filename] = link
            target = histories_dir / filename
            if not target.exists():
                payload = _download_hf_file(http_client, link)
                # Validate JSON before persisting so a partial/HTML response never poisons cache.
                json.loads(payload.decode("utf-8"))
                _atomic_write_bytes(target, payload)

        jsonl = "\n".join(json.dumps(r, separators=(",", ":")) for r in records) + "\n"
        _atomic_write_text(split_path, jsonl)

        category_counts: dict[str, int] = {}
        for record in records:
            category_counts[record["category"]] = category_counts.get(record["category"], 0) + 1
        manifest = {
            "repo_id": DATASET_REPO,
            "benchmark_csv": BENCHMARK_CSV_REPO_PATH,
            "per_category": per_category,
            "seed": seed,
            "total_cases": len(records),
            "unique_personas": len({r["persona_id"] for r in records}),
            "categories": dict(sorted(category_counts.items())),
        }
        _atomic_write_text(cache_dir / MANIFEST_FILENAME, json.dumps(manifest, indent=2) + "\n")
        return records
    except httpx.HTTPError as exc:
        raise SystemExit(
            f"Failed to download {DATASET_REPO} into {cache_dir}: {exc}. "
            "Check network access or pre-populate the cache directory."
        ) from exc
    finally:
        if owns_client:
            http_client.close()


def load_chat_history(history_path: Path) -> list[dict[str, str]]:
    """Load a cached PersonaMem-v2 32k history JSON, stripping the explicit persona system prompt."""
    if not history_path.exists():
        raise FileNotFoundError(f"Cached PersonaMem chat history not found: {history_path}")
    raw = json.loads(history_path.read_text(encoding="utf-8"))
    messages = raw.get("chat_history") if isinstance(raw, dict) else raw
    if not isinstance(messages, list):
        raise ValueError(f"Unexpected chat history format in {history_path}")

    cleaned: list[dict[str, str]] = []
    for item in messages:
        if not isinstance(item, Mapping):
            continue
        role = str(item.get("role", "")).strip().lower()
        # Critical for implicit personalization: chat_history_32k[0] is a system
        # message listing the explicit persona JSON. Drop all system messages so
        # GAIA must infer preferences strictly from dialogue turns.
        if role not in ("user", "assistant"):
            continue
        content = str(item.get("content", "")).strip()
        if not content:
            continue
        cleaned.append({"role": role, "content": content})
    return cleaned


def shape_sessions(
    messages: list[dict[str, str]],
    *,
    max_turns: int = SESSION_MAX_TURNS,
    max_chars: int = SESSION_MAX_CHARS,
) -> list[list[dict[str, str]]]:
    """Split a flat PersonaMem dialogue into chronological multi-turn sessions.

    Drops any ``system`` or blank messages, keeps every user prompt paired with
    its assistant reply, and bounds each session by turn and character limits so
    ``memory_engine.retain`` never truncates transcripts.
    """
    if max_turns <= 0 or max_chars <= 0:
        raise ValueError("max_turns and max_chars must be positive")

    turns = [
        {
            "role": str(m.get("role", "")).strip().lower(),
            "content": str(m.get("content", "")).strip(),
        }
        for m in messages
        if str(m.get("role", "")).strip().lower() in ("user", "assistant")
        and str(m.get("content", "")).strip()
    ]
    if not turns:
        return []

    # Group into atomic user-initiated exchanges so an assistant reply never
    # lands in a different session from the user turn it answered.
    exchanges: list[list[dict[str, str]]] = []
    current_exchange: list[dict[str, str]] = []
    for turn in turns:
        if turn["role"] == "user" and current_exchange:
            exchanges.append(current_exchange)
            current_exchange = [turn]
        else:
            current_exchange.append(turn)
    if current_exchange:
        exchanges.append(current_exchange)

    sessions: list[list[dict[str, str]]] = []
    current_session: list[dict[str, str]] = []
    current_chars = 0
    for exchange in exchanges:
        exchange_chars = sum(len(turn["content"]) for turn in exchange)
        exceeds_turns = len(current_session) + len(exchange) > max_turns
        exceeds_chars = current_chars + exchange_chars > max_chars
        if current_session and (exceeds_turns or exceeds_chars):
            sessions.append(current_session)
            current_session = []
            current_chars = 0
        current_session.extend(exchange)
        current_chars += exchange_chars
    if current_session:
        sessions.append(current_session)
    return sessions


def format_mcq_prompt(
    user_query: str,
    options: Mapping[str, str],
    memories: list[str],
) -> str:
    """Render the official PersonaMem-v2 MCQ prompt grounded in GAIA's recalled memories."""
    memories_block = "\n\n".join(memories) if memories else "(no memories recalled)"
    options_block = "\n".join(f"{letter}. {options[letter]}" for letter in sorted(options))
    query_with_instruction = f"{user_query.strip()} {RECALL_INSTRUCTION}"
    return _MCQ_PROMPT_TEMPLATE.format(
        memories=memories_block,
        user_query=query_with_instruction,
        options_block=options_block,
    )


def extract_choice_letter(response: str) -> str:
    """Extract the predicted option letter (A-D) from a PersonaMem MCQ response."""
    if not response:
        return ""
    for pattern in _CHOICE_PATTERNS:
        matches = list(pattern.finditer(response))
        if matches:
            return str(matches[-1].group(1)).upper()
    return ""


def grade_mcq(predicted_letter: str, correct_letter: str) -> bool:
    """Return True iff predicted_letter is a valid option matching correct_letter."""
    predicted = predicted_letter.strip().upper()
    correct = correct_letter.strip().upper()
    return bool(predicted) and predicted in OPTION_LETTERS and predicted == correct


def _score_personamem_exact(case: Case, run: CaseRun) -> float:
    """Deterministic exact-choice gate for PersonaMem-v2."""
    if run.error:
        return 0.0
    pmem = case.expected.get("personamem") or {}
    correct_letter = str(pmem.get("correct_letter") or "").strip().upper()
    if not correct_letter:
        return 0.0
    predicted = extract_choice_letter(run.text)
    if not predicted and isinstance(run.end_state, Mapping):
        predicted = str(run.end_state.get("predicted_letter") or "").strip().upper()
    return 1.0 if grade_mcq(predicted, correct_letter) else 0.0


async def _ensure_backend(tracker: EvalCostTracker, provider: ProviderConfig) -> None:
    """Bootstrap GAIA's in-process memory stack once per process and verify Postgres/Redis."""
    global _BACKEND_PATCHED

    from app.db.postgresql import get_postgresql_engine, init_postgresql_engine
    from scripts.evals.suites import memory as memory_suite

    async with _BACKEND_LOCK:
        if not _BACKEND_PATCHED:
            from redis.asyncio import Redis

            from app.agents.llm.client import register_llm_providers
            from app.config.settings import settings
            from app.db.redis import redis_cache
            from app.embeddings.engine import embed_batch
            from app.memory import ingestion, management
            from app.models.payment_models import PlanType
            from app.services.payments.payment_service import payment_service
            from scripts.memory_benchmark.extraction_meter import meter_extraction
            from scripts.memory_benchmark.replay import benchmark_clock

            if not settings.POSTGRES_URL:
                raise InfraError("postgres", "POSTGRES_URL must be set to run the personamem suite")
            memory_suite._refuse_non_development_target(settings.ENV, settings.POSTGRES_URL)

            # Register the real LazyLoader provider (matching longmemeval.py) so
            # every caller that bound get_postgresql_engine at import time works.
            init_postgresql_engine()
            try:
                await get_postgresql_engine()
            except Exception as exc:
                raise InfraError("postgres", str(exc)) from exc

            try:
                if redis_cache.redis is None:
                    redis_client = Redis.from_url(settings.REDIS_URL, decode_responses=True)
                    await redis_client.ping()
                    redis_cache.redis = redis_client
                else:
                    await redis_cache.verify_connection()
            except Exception as exc:
                raise InfraError("redis", str(exc)) from exc

            await embed_batch(["warmup"])
            register_llm_providers()
            meter_extraction(tracker)
            benchmark_clock()

            async def _pro_plan(_user_id: str) -> PlanType:
                # Throwaway benchmark users have no subscription row; the free-tier
                # 50-fact cap would silently drop extracted preferences mid-history.
                return PlanType.PRO

            async def _noop_consolidation(*_args: object, **_kwargs: object) -> None:
                return None

            patch.object(payment_service, "get_cached_plan_type", _pro_plan).start()
            patch.object(ingestion, "schedule_consolidation", _noop_consolidation).start()
            patch.object(ingestion, "schedule_memory_vfs_sync", return_value=None).start()
            patch.object(management, "schedule_memory_vfs_sync", return_value=None).start()
            _BACKEND_PATCHED = True

        if provider.lane == "custom":
            memory_suite._force_the_pinned_lane()

    try:
        await get_postgresql_engine()
    except RuntimeError as exc:
        raise InfraError("postgres", str(exc)) from exc


async def _ingest_sessions(user_id: str, sessions: list[list[dict[str, str]]]) -> datetime:
    """Replay sessions chronologically through GAIA's exact memory write pipeline."""
    from app.constants.memory import MemorySourceType
    from app.memory.chat_index import index_chat
    from app.memory.engine import memory_engine
    from scripts.memory_benchmark.replay import set_benchmark_now
    from scripts.memory_benchmark.runner import BASE_DATE
    from scripts.memory_benchmark.users import create_chat, create_user

    await create_user(user_id)
    for index, session_messages in enumerate(sessions):
        at = BASE_DATE + timedelta(days=index)
        conversation_id = f"{user_id}-s{index}"
        await create_chat(user_id, conversation_id, session_messages, at)
        set_benchmark_now(at)
        await index_chat(conversation_id, user_id)
        await memory_engine.retain(
            user_id,
            session_messages,
            source_type=MemorySourceType.CONVERSATION,
            conversation_id=conversation_id,
            now=at,
        )
    return BASE_DATE + timedelta(days=len(sessions))


async def _consolidate_core_profile(user_id: str) -> None:
    """Consolidate user.md and memory.md once after history ingestion."""
    from app.constants.memory import MemoryDocType
    from app.memory.engine import memory_engine

    await memory_engine.consolidate(
        user_id,
        [MemoryDocType.USER_MD, MemoryDocType.MEMORY_MD],
    )


async def _count_stored_facts(user_id: str) -> int:
    """Return the count of live facts stored for user_id after ingestion."""
    from app.memory import pg_store

    return await pg_store.count_live_memories(user_id)


async def _recall_notes(user_id: str, query: str) -> list[str]:
    """Retrieve memories via GAIA's exact read path (core profile, facts, episodes, chat passages)."""
    from app.agents.tools.memory_tools import chat_note
    from app.memory.engine import memory_engine
    from app.memory.mappers import entry_to_note

    core_context = (await memory_engine.get_core_context(user_id)).strip()
    # Positional (user_id, query): @Cacheable key generator reads args[0]/args[1].
    recalled = await memory_engine.recall(user_id, query, limit=20)
    episode_hits = await memory_engine.recall_episodes(user_id, query, limit=12)
    chats = await memory_engine.recall_chats(user_id, query)
    notes = (
        [entry_to_note(m) for m in recalled.memories]
        + [f"(journal {hit.date.isoformat()}) {hit.text}" for hit in episode_hits[:12]]
        + [chat_note(chat) for chat in chats]
    )
    if core_context:
        notes.insert(0, core_context)
    return notes


async def _answer_mcq(
    record: PersonaMemRecord,
    memories: list[str],
    user_id: str,
) -> tuple[str, str]:
    """Answer one PersonaMem-v2 MCQ from recalled memories via GAIA's metered structured caller."""
    from langchain_core.messages import HumanMessage

    from app.memory.extraction import _invoke_structured

    prompt = format_mcq_prompt(record["user_query"], record["options"], memories)
    result = await _invoke_structured(
        _McqAnswer,
        [HumanMessage(content=prompt)],
        operation="personamem_answer",
        user_id=user_id,
    )
    if result is None:
        raise RuntimeError(f"no MCQ answer from the model for {record['case_id']}")
    letter = result.choice.strip().upper()
    response_text = f"{result.reasoning.strip()}\n\nFinal Answer: {letter}"
    return letter, response_text


@register_suite("personamem")
class PersonaMemSuite(Suite):
    """PersonaMem-v2 implicit personalization memory suite."""

    name = "personamem"
    project = "gaia-personamem"
    label = "PersonaMem-v2"

    EXTRA_GATES: ClassVar[ExtraGates] = {"personamem_exact": _score_personamem_exact}

    def __init__(
        self,
        cfg: EvalConfig,
        *,
        cache_dir: Path | None = None,
        per_category: int | None = None,
        seed: int = DEFAULT_SEED,
    ) -> None:
        self.cfg = cfg
        self._cache_dir = cache_dir or CACHE_DIR
        self._per_category = per_category
        self._seed = seed
        self._records: dict[str, PersonaMemRecord] | None = None

    def _load_records(self) -> list[PersonaMemRecord]:
        per_category = (
            self._per_category if self._per_category is not None else _per_category_limit()
        )
        records = ensure_cached_split(
            self._cache_dir,
            per_category=per_category,
            seed=self._seed,
        )
        self._records = {record["case_id"]: record for record in records}
        return records

    def _record(self, case_id: str) -> PersonaMemRecord | None:
        if self._records is None:
            self._load_records()
        return (self._records or {}).get(case_id)

    @override
    def load_cases(self, cfg: EvalConfig) -> list[Case]:
        del cfg
        records = self._load_records()
        cases: list[Case] = []
        seen_ids: set[str] = set()
        for record in records:
            case_id = record["case_id"]
            if case_id in seen_ids:
                raise SystemExit(f"Duplicate PersonaMem case_id {case_id!r} in cached split.")
            seen_ids.add(case_id)
            category = record["category"]
            cases.append(
                Case(
                    id=case_id,
                    ticket=f"[{category}] {record['user_query'][:140]}",
                    prompt=record["user_query"],
                    expected={
                        "category": category,
                        "personamem": {
                            "persona_id": record["persona_id"],
                            "pref_type": record["pref_type"],
                            "preference": record["preference"],
                            "prev_pref": record["prev_pref"],
                            "who": record["who"],
                            "updated": record["updated"],
                            "sensitive_info": record["sensitive_info"],
                            "conversation_scenario": record["conversation_scenario"],
                            "correct_letter": record["correct_letter"],
                            "correct_answer": record["correct_answer"],
                            "options": record["options"],
                        },
                        "score": {"gates": ["personamem_exact"]},
                    },
                    setup={
                        "case_id": case_id,
                        "history_file": record["history_file"],
                    },
                    tags=build_tags(record, category),
                )
            )
        for case in cases:
            validate_gates(self.name, case.id, case.gates, self.EXTRA_GATES)
        return cases

    @override
    def transport(
        self,
        case: Case,
        cfg: EvalConfig,
        tracker: EvalCostTracker,
        provider: ProviderConfig,
    ) -> Awaitable[CaseRun]:
        del cfg
        return self._run_case(case, tracker, provider)

    async def _run_case(
        self,
        case: Case,
        tracker: EvalCostTracker,
        provider: ProviderConfig,
    ) -> CaseRun:
        deadline = _case_timeout_s()
        try:
            return await asyncio.wait_for(
                self._run_case_inner(case, tracker, provider),
                timeout=deadline,
            )
        except TimeoutError:
            return CaseRun(
                case_id=case.id,
                provider=provider.name,
                model=provider.model,
                error=f"case timed out after {deadline:.0f}s",
            )

    async def _run_case_inner(
        self,
        case: Case,
        tracker: EvalCostTracker,
        provider: ProviderConfig,
    ) -> CaseRun:
        from scripts.memory_benchmark.replay import set_benchmark_now
        from scripts.memory_benchmark.users import benchmark_user_id, delete_user
        from shared.py.analytics.catalog.attribution import Trigger
        from shared.py.analytics.context import analytics_context, worker_context

        await _ensure_backend(tracker, provider)

        record = self._record(case.written_as)
        if record is None:
            return CaseRun(
                case_id=case.id,
                provider=provider.name,
                model=provider.model,
                error="dataset record not found",
            )

        history_path = self._cache_dir / HISTORIES_DIRNAME / record["history_file"]
        raw_turns = load_chat_history(history_path)
        sessions = shape_sessions(raw_turns)
        if not sessions:
            return CaseRun(
                case_id=case.id,
                provider=provider.name,
                model=provider.model,
                error=f"chat history {history_path.name} had no dialogue turns",
            )

        user_id = benchmark_user_id(f"pmem-{case.written_as}")
        tokens_in_before = tracker.total_input
        tokens_out_before = tracker.total_output
        try:
            with analytics_context(worker_context(Trigger.SYSTEM)):
                query_at = await _ingest_sessions(user_id, sessions)
                set_benchmark_now(query_at)
                await _consolidate_core_profile(user_id)
                stored_facts_count = await _count_stored_facts(user_id)
                notes = await _recall_notes(user_id, record["user_query"])
                predicted_letter, response_text = await _answer_mcq(record, notes, user_id)
        finally:
            with suppress(Exception):
                await delete_user(user_id)

        correct = grade_mcq(predicted_letter, record["correct_letter"])
        return CaseRun(
            case_id=case.id,
            provider=provider.name,
            model=provider.model,
            messages=[
                {"role": "user", "content": case.prompt},
                {"role": "assistant", "content": response_text},
            ],
            tool_calls=[],
            end_state={
                "predicted_letter": predicted_letter,
                "correct_letter": record["correct_letter"],
                "personamem_exact": 1.0 if correct else 0.0,
                "category": record["category"],
                "sessions_ingested": len(sessions),
                "stored_facts_count": stored_facts_count,
                "recalled_notes_count": len(notes),
            },
            text=response_text,
            raw=[
                {
                    "category": record["category"],
                    "predicted_letter": predicted_letter,
                    "correct_letter": record["correct_letter"],
                    "correct": correct,
                    "recalled_notes_preview": notes[:10],
                }
            ],
            tokens_in=tracker.total_input - tokens_in_before,
            tokens_out=tracker.total_output - tokens_out_before,
        )

    @override
    def score(self, case: Case, run: CaseRun) -> dict[str, float]:
        if run.error:
            return {}
        return {"personamem_exact": _score_personamem_exact(case, run)}

    @override
    def finalize_scorers(self, cfg: EvalConfig) -> list[BaseMetric]:
        del cfg
        # PersonaMem-v2 MCQ verdicts are deterministic exact-choice checks, so
        # Opik finalize adds no judge cost.
        return []
