"""MultiChallenge suite for multi-turn memory, retention, coherence, and editing.

Evaluates GAIA's live chat pipeline on ScaleAI/MultiChallenge (266 instances
across inference_memory, instruction_retention, self_coherence, and
reliable_versioned_editing), caching the Hugging Face parquet under
scripts/evals/.cache/multichallenge/.

By default (MULTICHALLENGE_MODE=official), each case seeds the reference
conversation prefix (every prior user and assistant turn) into the fresh
conversation's Postgres log and LangGraph checkpoint, then sends the final user
turn live through core.live_chat, meters Postgres llm_calls tokens and USD cost,
and grades the final reply against the official binary rubric. Set
MULTICHALLENGE_MODE=live_replay to replay all user turns live instead.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping, Sequence
import contextlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import sys
import time
from typing import ClassVar, Literal, TypedDict, cast, override
import uuid

import httpx
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langgraph.graph import END, StateGraph
from opik.evaluation.metrics import score_result
from opik.evaluation.metrics.base_metric import BaseMetric
import pandas as pd
from pydantic import BaseModel

from app.constants.chat import ConversationSource
from app.constants.conversation import LOG_SEQ, MESSAGE_HANDLE
from app.db.repositories.conversation_entries import EMPTY_LOG_STATE, content_values
from app.models.conversation_log_models import (
    ConversationState,
    Entry,
    LoggedEntry,
    Reply,
    ReplySettled,
    Transition,
    UserMessage,
)
from app.override.langgraph_bigtool.utils import State
from app.services.conversation.comms_input import entry_message_id
from app.services.conversation.reducer import reduce
from scripts.evals.core.cost import EvalCostTracker, estimate_tokens
from scripts.evals.core.dev_users import provision
from scripts.evals.core.gates import SELF_SCORED, ExtraGates, validate_gates
from scripts.evals.core.judge import judge as run_structured_judge
from scripts.evals.core.live_chat import (
    Turn,
    TurnOptions,
    called_tools,
    open_conversation,
    read_turn,
)
from scripts.evals.core.providers import EvalConfig, ProviderConfig
from scripts.evals.core.runner import Suite, register_suite
from scripts.evals.core.scorers import EXECUTOR_HANDOFF_TOOL, Gate
from scripts.evals.core.types import Case, CaseRun, ProviderError
from scripts.evals.suites.quality import turns_for
from shared.py.conversation_wire import ReplyOutcome
from shared.py.ids import new_object_id

DATASET_REPO = "ScaleAI/MultiChallenge"
DATASET_FILE = "data/test-00000-of-00001.parquet"
DATASET_URL = f"https://huggingface.co/datasets/{DATASET_REPO}/resolve/main/{DATASET_FILE}"

CACHE_DIR = Path(__file__).resolve().parent.parent / ".cache" / "multichallenge"
CACHE_PATH = CACHE_DIR / "test-00000-of-00001.parquet"

DEFAULT_API_BASE = "http://localhost:9460"
DEV_USER_HEADER = "X-Dev-User"
GATE_NAME = "multichallenge_pass"

DEFAULT_TURN_TIMEOUT_S = 180.0
DEFAULT_DELIVERY_WAIT_S = 120.0
DEFAULT_CASE_TIMEOUT_S = 600.0
JUDGE_TIMEOUT_S = 120.0
JUDGE_LABEL = "eval:multichallenge_judge"

AXES: tuple[str, ...] = (
    "inference_memory",
    "instruction_retention",
    "self_coherence",
    "reliable_versioned_editing",
)

#: Dataset uses RELIABLE_VERSION_EDITING; normalize every official variant
#: to GAIA's canonical 4-axis names.
AXIS_ALIASES: dict[str, str] = {
    "inference_memory": "inference_memory",
    "instruction_retention": "instruction_retention",
    "self_coherence": "self_coherence",
    "reliable_version_editing": "reliable_versioned_editing",
    "reliable_versioned_editing": "reliable_versioned_editing",
}

MODE_OFFICIAL: Literal["official"] = "official"
MODE_LIVE_REPLAY: Literal["live_replay"] = "live_replay"
MultiChallengeMode = Literal["official", "live_replay"]
_VALID_MODES = frozenset({MODE_OFFICIAL, MODE_LIVE_REPLAY})

REQUIRED_COLUMNS: tuple[str, ...] = (
    "question_id",
    "axis",
    "conversation",
    "target_question",
    "pass_criteria",
)

_BINARY_VERDICTS = frozenset({"YES", "NO"})


class ConversationUsage(TypedDict):
    """Metered LLM usage summed across every call in one conversation."""

    input_tokens: int
    cached_tokens: int
    output_tokens: int
    reasoning_tokens: int
    cost_usd: float
    llm_calls: int


class JudgeOutcome(TypedDict):
    """Structured binary rubric verdict stored in CaseRun.end_state['judge']."""

    verdict: Literal["YES", "NO"]
    pass_criteria: Literal["YES", "NO"]
    passed: bool
    reasoning: str
    target_question: str


class AxisSummary(TypedDict):
    """Per-axis aggregate metrics across a slice of MultiChallenge records."""

    axis: str
    total: int
    graded: int
    passed: int
    failed: int
    errored: int
    pass_rate: float
    avg_duration_s: float
    p50_duration_s: float
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    cost_usd: float


class MultiChallengeVerdict(BaseModel):
    """Structured output returned by the MultiChallenge binary rubric judge."""

    reasoning: str
    verdict: Literal["YES", "NO"]


class SeededHistorySummary(TypedDict):
    """Counts recorded after seeding a reference prefix into Postgres and LangGraph."""

    seeded_turns: int
    log_entries: int
    log_head: int
    checkpoint_messages: int


@dataclass(frozen=True)
class SeededHistory:
    """Synchronized conversation log entries, reduced head state, and LangGraph messages."""

    entries: tuple[LoggedEntry, ...]
    state: ConversationState
    checkpoint_messages: tuple[AnyMessage, ...]


JudgeCallable = Callable[
    [Sequence[Mapping[str, str]], str, str, str],
    Awaitable[MultiChallengeVerdict],
]
UsageFetcher = Callable[[str], Awaitable[ConversationUsage | None]]
HistorySeeder = Callable[
    [str, Sequence[Mapping[str, str]]],
    Awaitable[SeededHistorySummary],
]


def multichallenge_mode() -> MultiChallengeMode:
    """Resolve the execution mode from MULTICHALLENGE_MODE (default official)."""
    raw = os.environ.get("MULTICHALLENGE_MODE", MODE_OFFICIAL).strip().lower()
    if not raw or raw == MODE_OFFICIAL:
        return MODE_OFFICIAL
    if raw == MODE_LIVE_REPLAY:
        return MODE_LIVE_REPLAY
    raise ValueError(f"MULTICHALLENGE_MODE must be one of {sorted(_VALID_MODES)}, got {raw!r}")


def api_base_url() -> str:
    """Resolve the live GAIA API base URL from environment variables."""
    raw = (
        os.environ.get("MULTICHALLENGE_API_URL")
        or os.environ.get("EVALS_DEV_API_BASE")
        or os.environ.get("GAIA_API_URL")
        or DEFAULT_API_BASE
    )
    return raw.rstrip("/")


def normalize_axis(raw: object) -> str:
    """Normalize a MultiChallenge axis label to one of the four canonical names."""
    text = str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    normalized = AXIS_ALIASES.get(text)
    if normalized is None:
        raise ValueError(
            f"unknown MultiChallenge axis {raw!r}; expected one of {sorted(AXIS_ALIASES)}"
        )
    return normalized


def normalize_binary_label(raw: object, *, field_name: str) -> Literal["YES", "NO"]:
    """Validate and normalize a binary YES/NO rubric label."""
    label = str(raw or "").strip().upper()
    if label not in _BINARY_VERDICTS:
        raise ValueError(f"{field_name} must be 'YES' or 'NO', got {raw!r}")
    return cast("Literal['YES', 'NO']", label)


def _as_clean_str(value: object) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() in {"nan", "nat", "none"} else text


def _as_positive_int(value: object, default: int) -> int:
    text = _as_clean_str(value)
    if not text:
        return default
    try:
        parsed = int(float(text))
    except ValueError:
        return default
    return parsed if parsed > 0 else default


def _to_sequence(value: object, label: str) -> list[object]:
    """Convert a list, tuple, or numpy array into a Python list."""
    if isinstance(value, (list, tuple)):
        return list(value)
    tolist = getattr(value, "tolist", None)
    if callable(tolist):
        converted = tolist()
        if isinstance(converted, list):
            return list(cast("Sequence[object]", converted))
    raise ValueError(f"expected sequence for {label}, got {type(value).__name__}")


def parse_conversation_turns(raw: object) -> list[dict[str, str]]:
    """Parse a MultiChallenge conversation from columnar parquet or list-of-dicts format."""
    turns: list[dict[str, str]] = []
    if isinstance(raw, Mapping):
        mapping = cast("Mapping[str, object]", raw)
        if "role" not in mapping or "content" not in mapping:
            raise ValueError("columnar conversation mapping must carry 'role' and 'content'")
        roles = _to_sequence(mapping["role"], "conversation.role")
        contents = _to_sequence(mapping["content"], "conversation.content")
        if len(roles) != len(contents):
            raise ValueError(
                f"conversation role/content length mismatch: {len(roles)} vs {len(contents)}"
            )
        for role_val, content_val in zip(roles, contents):
            role = str(role_val or "").strip().lower()
            content = str(content_val or "").strip()
            if not role or not content:
                raise ValueError("conversation turn has empty role or content")
            turns.append({"role": role, "content": content})
    else:
        entries = _to_sequence(raw, "conversation")
        for entry in entries:
            if not isinstance(entry, Mapping):
                raise ValueError(f"conversation turn must be a mapping, got {type(entry).__name__}")
            entry_map = cast("Mapping[str, object]", entry)
            role = str(entry_map.get("role") or "").strip().lower()
            content = str(entry_map.get("content") or "").strip()
            if not role or not content:
                raise ValueError("conversation turn has empty role or content")
            turns.append({"role": role, "content": content})
    if not turns:
        raise ValueError("MultiChallenge conversation is empty")
    return turns


def extract_user_turns(turns: Sequence[Mapping[str, str]]) -> list[str]:
    """Return ordered user turns from a parsed conversation; final turn must be a user turn."""
    if not turns:
        raise ValueError("MultiChallenge conversation has no turns")
    if turns[-1].get("role") != "user":
        raise ValueError(
            f"MultiChallenge conversation must end with a 'user' turn, got {turns[-1].get('role')!r}"
        )
    user_turns = [
        str(turn["content"]).strip()
        for turn in turns
        if turn.get("role") == "user" and str(turn.get("content") or "").strip()
    ]
    if not user_turns:
        raise ValueError("MultiChallenge conversation contains no user turns")
    return user_turns


def _validate_rows(rows: Sequence[Mapping[str, object]]) -> None:
    if not rows:
        raise RuntimeError("MultiChallenge dataset contains zero rows")
    first = rows[0]
    missing = [col for col in REQUIRED_COLUMNS if col not in first]
    if missing:
        raise RuntimeError(f"MultiChallenge dataset missing required columns: {missing}")


def parse_dataset_rows(rows: Sequence[Mapping[str, object]]) -> list[Case]:
    """Convert raw MultiChallenge dataset rows into validated eval harness Cases."""
    _validate_rows(rows)
    cases: list[Case] = []
    seen_ids: set[str] = set()
    for index, row in enumerate(rows):
        question_id = _as_clean_str(row.get("question_id")) or f"row-{index:03d}"
        case_id = f"mc-{question_id}"
        if case_id in seen_ids:
            raise ValueError(f"duplicate MultiChallenge question_id {question_id!r}")
        seen_ids.add(case_id)

        axis = normalize_axis(row.get("axis"))
        full_turns = parse_conversation_turns(row.get("conversation"))
        user_turns = extract_user_turns(full_turns)
        target_question = _as_clean_str(row.get("target_question"))
        if not target_question:
            raise ValueError(f"MultiChallenge case {case_id}: target_question is empty")
        pass_criteria = normalize_binary_label(
            row.get("pass_criteria"), field_name=f"{case_id}.pass_criteria"
        )
        num_turns = _as_positive_int(row.get("num_turns"), default=len(full_turns))

        cases.append(
            Case(
                id=case_id,
                ticket=f"MultiChallenge {question_id} ({axis}, {len(user_turns)} user turns)",
                prompt=user_turns[-1],
                expected={
                    "category": axis,
                    "multichallenge": {
                        "question_id": question_id,
                        "axis": axis,
                        "target_question": target_question,
                        "pass_criteria": pass_criteria,
                        "num_turns": num_turns,
                        "user_turns_count": len(user_turns),
                    },
                    "score": {"gates": [GATE_NAME]},
                },
                tags=["multichallenge", axis, f"axis:{axis}", f"turns:{len(user_turns)}"],
                transport="http-live-chat",
                setup={
                    "question_id": question_id,
                    "axis": axis,
                    "turns": user_turns,
                    "reference_conversation": full_turns,
                },
            )
        )
    return cases


def stratify_by_axis(cases: Sequence[Case]) -> list[Case]:
    """Interleave cases round-robin across the four official axes.

    Taking the first 4 * k cases (for example --limit 12) yields an exact
    stratified sample of k cases per axis in deterministic order.
    """
    buckets: dict[str, list[Case]] = {axis: [] for axis in AXES}
    for case in cases:
        axis = str(case.expected.get("category") or "")
        buckets.setdefault(axis, []).append(case)
    axis_order = [*AXES, *(k for k in sorted(buckets) if k not in AXES)]
    ordered: list[Case] = []
    while any(buckets[axis] for axis in axis_order):
        for axis in axis_order:
            if buckets[axis]:
                ordered.append(buckets[axis].pop(0))
    return ordered


def filter_cases(
    cases: Sequence[Case],
    *,
    raw_ids: str | None = None,
    raw_axes: str | None = None,
) -> list[Case]:
    """Filter cases by optional comma-separated axis names and/or question/case IDs."""
    selected = list(cases)
    if raw_axes:
        wanted_axes = {normalize_axis(part) for part in raw_axes.split(",") if part.strip()}
        if wanted_axes:
            selected = [
                case for case in selected if str(case.expected.get("category")) in wanted_axes
            ]
    if raw_ids:
        wanted_ids = {
            token.removeprefix("mc-") for part in raw_ids.split(",") if (token := part.strip())
        }
        if wanted_ids:
            selected = [case for case in selected if case.id.removeprefix("mc-") in wanted_ids]
    return selected


def ensure_dataset_cached(
    cache_path: Path = CACHE_PATH,
    *,
    url: str = DATASET_URL,
) -> Path:
    """Return the local parquet cache path, downloading atomically on first use."""
    if cache_path.exists() and cache_path.stat().st_size > 0:
        return cache_path
    headers: dict[str, str] = {}
    token = os.environ.get("HF_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    response = httpx.get(url, headers=headers, timeout=120.0, follow_redirects=True)
    if response.status_code != 200:
        raise RuntimeError(
            f"failed to download {DATASET_REPO} ({url}): "
            f"HTTP {response.status_code}: {response.text[:300]}"
        )
    if not response.content:
        raise RuntimeError(f"downloaded empty parquet body from {url}")
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = cache_path.with_suffix(f".{uuid.uuid4().hex}.tmp")
    tmp_path.write_bytes(response.content)
    tmp_path.replace(cache_path)
    return cache_path


def load_dataset_rows(cache_path: Path = CACHE_PATH) -> list[dict[str, object]]:
    """Read MultiChallenge parquet rows from the local cache (downloading if missing)."""
    parquet_path = ensure_dataset_cached(cache_path)
    frame = pd.read_parquet(parquet_path, engine="pyarrow")
    return [
        {str(key): value for key, value in row.items()} for row in frame.to_dict(orient="records")
    ]


# ---------------------------------------------------------------------------
# MultiChallenge official binary rubric judge.
# ---------------------------------------------------------------------------


def build_judge_prompt(
    transcript: Sequence[Mapping[str, str]],
    final_response: str,
    target_question: str,
    axis: str,
) -> str:
    """Build the binary rubric evaluation prompt for a MultiChallenge instance."""
    history_lines: list[str] = []
    # Exclude the final assistant message from the history block so the judge
    # sees clear separation between prior context and the graded response.
    prior = (
        list(transcript[:-1])
        if transcript and transcript[-1].get("role") == "assistant"
        else list(transcript)
    )
    for idx, message in enumerate(prior, start=1):
        role = str(message.get("role") or "unknown").upper()
        content = str(message.get("content") or "")
        history_lines.append(f"[Turn {idx} - {role}]\n{content}")
    history_block = "\n\n".join(history_lines) if history_lines else "[No prior turns]"

    return (
        "You are an impartial, strict evaluator for the MultiChallenge multi-turn "
        "conversation benchmark.\n"
        f"Evaluation axis: {axis}\n\n"
        "You are given:\n"
        "1. The conversation history up through the user's final prompt.\n"
        "2. The assistant's final response to that final user prompt.\n"
        "3. A binary target rubric question about the assistant's final response.\n\n"
        "Rules:\n"
        "- Evaluate ONLY whether the assistant's final response satisfies the target "
        "question given the conversation history.\n"
        "- Answer YES only if the response clearly and completely satisfies every "
        "requirement in the target question.\n"
        "- Answer NO if any requirement is missed, contradicted, ignored, or only "
        "partially satisfied.\n"
        "- Explain your reasoning briefly and concisely before giving verdict YES or NO.\n\n"
        f"=== CONVERSATION HISTORY ===\n{history_block}\n\n"
        f"=== ASSISTANT FINAL RESPONSE ===\n{final_response}\n\n"
        f"=== TARGET QUESTION ===\n{target_question}\n"
    )


def score_verdict(verdict: str, pass_criteria: str) -> float:
    """Convert a binary judge verdict and pass criterion into a 1.0/0.0 score."""
    norm_verdict = normalize_binary_label(verdict, field_name="verdict")
    norm_criteria = normalize_binary_label(pass_criteria, field_name="pass_criteria")
    return 1.0 if norm_verdict == norm_criteria else 0.0


async def grade_multichallenge_response(
    transcript: Sequence[Mapping[str, str]],
    final_response: str,
    target_question: str,
    axis: str,
) -> MultiChallengeVerdict:
    """Grade GAIA's final response via the shared structured LLM judge in core.judge."""
    prompt = build_judge_prompt(transcript, final_response, target_question, axis)
    return await run_structured_judge(
        MultiChallengeVerdict,
        prompt,
        label=JUDGE_LABEL,
        timeout=JUDGE_TIMEOUT_S,
    )


class MultiChallengeMetric(Gate):
    """Opik metric exposing the MultiChallenge binary rubric verdict at finalize time."""

    def __init__(self) -> None:
        super().__init__(GATE_NAME)

    @override
    def score(
        self,
        output: str = "",
        expected: object = None,
        end_state: object = None,
        **_ignored: object,
    ) -> score_result.ScoreResult:
        del output, expected
        state = cast("dict[str, object]", end_state) if isinstance(end_state, dict) else {}
        judge_data = state.get("judge")
        if not isinstance(judge_data, dict):
            return score_result.ScoreResult(
                name=self.name,
                value=0.0,
                reason="no MultiChallenge judge verdict recorded",
                scoring_failed=True,
            )
        verdict = str(judge_data.get("verdict") or "")
        criteria = str(judge_data.get("pass_criteria") or "YES")
        reasoning = str(judge_data.get("reasoning") or "")
        try:
            value = score_verdict(verdict, criteria)
        except ValueError as exc:
            return score_result.ScoreResult(
                name=self.name,
                value=0.0,
                reason=str(exc),
                scoring_failed=True,
            )
        return score_result.ScoreResult(
            name=self.name,
            value=value,
            reason=f"verdict={verdict} expected={criteria} — {reasoning[:240]}",
            metadata={"verdict": verdict, "pass_criteria": criteria, "reasoning": reasoning},
        )


# ---------------------------------------------------------------------------
# Live chat multi-turn transport + real Postgres llm_calls usage metering.
# ---------------------------------------------------------------------------


def compose_turn_response(turn: Turn) -> str:
    """Combine a turn's user-visible comms reply and any delivered executor write-ups."""
    parts: list[str] = []
    if not turn.is_empty:
        parts.append(turn.reply.strip())
    for delivered in turn.delivered:
        cleaned = delivered.strip()
        if cleaned:
            parts.append(cleaned)
    return "\n\n".join(parts).strip()


def _query_conversation_usage_sync(
    postgres_url: str, conversation_id: str
) -> ConversationUsage | None:
    """Read exact token and USD totals for one conversation from Postgres llm_calls."""
    import psycopg

    with psycopg.connect(postgres_url, connect_timeout=5) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                coalesce(sum(input_tokens), 0),
                coalesce(sum(cached_tokens), 0),
                coalesce(sum(output_tokens), 0),
                coalesce(sum(reasoning_tokens), 0),
                coalesce(sum(cost_usd), 0),
                count(*)
            FROM llm_calls
            WHERE conversation_id = %s
            """,
            (conversation_id,),
        )
        row = cur.fetchone()
    if row is None:
        return None
    inp, cached, out, reasoning, usd, calls = (
        int(row[0] or 0),
        int(row[1] or 0),
        int(row[2] or 0),
        int(row[3] or 0),
        float(row[4] or 0.0),
        int(row[5] or 0),
    )
    if not (inp or out or calls or usd > 0.0):
        return None
    return ConversationUsage(
        input_tokens=max(0, inp),
        cached_tokens=max(0, cached),
        output_tokens=max(0, out),
        reasoning_tokens=max(0, reasoning),
        cost_usd=round(max(0.0, usd), 6),
        llm_calls=max(0, calls),
    )


async def fetch_conversation_usage(
    conversation_id: str,
    *,
    postgres_url: str | None = None,
) -> ConversationUsage | None:
    """Fetch real metered tokens/cost from Postgres llm_calls if POSTGRES_URL is available."""
    db_url = postgres_url if postgres_url is not None else os.environ.get("POSTGRES_URL", "")
    db_url = db_url.strip()
    if not db_url:
        return None
    for attempt in range(2):
        try:
            usage = await asyncio.to_thread(_query_conversation_usage_sync, db_url, conversation_id)
        except Exception as exc:
            print(
                f"[multichallenge] Postgres usage lookup failed for {conversation_id}: {exc}",
                file=sys.stderr,
            )
            return None
        if usage is not None:
            return usage
        if attempt == 0:
            await asyncio.sleep(0.25)
    return None


def _build_wire_summary(usage: ConversationUsage) -> dict[str, object]:
    return {
        "calls": usage["llm_calls"],
        "failed": 0,
        "input": usage["input_tokens"],
        "cached": usage["cached_tokens"],
        "written": 0,
        "output": usage["output_tokens"],
        "reasoning": usage["reasoning_tokens"],
        "usd": usage["cost_usd"],
        "unpriced": [],
        "each": [],
    }


def _extract_turn_tools(turn: Turn) -> list[dict[str, object]]:
    calls = called_tools(turn.tool_data)
    if turn.delegated:
        calls.insert(0, {"name": EXECUTOR_HANDOFF_TOOL, "args": {}})
    return calls


# ---------------------------------------------------------------------------
# Official reference-prefix seeding into Postgres conversation log + LangGraph.
# ---------------------------------------------------------------------------


def _append_seed_entry(
    state: ConversationState,
    entries: list[LoggedEntry],
    entry: Entry,
    at: datetime,
) -> tuple[ConversationState, LoggedEntry]:
    logged = LoggedEntry(seq=state.head + 1, at=at, entry=entry)
    transition = reduce(state, logged)
    if not isinstance(transition, Transition):
        raise RuntimeError(
            f"seed log entry rejected at seq {logged.seq} ({entry.kind}): {transition.reason}"
        )
    entries.append(logged)
    return transition.state, logged


def build_seeded_history(
    prefix_turns: Sequence[Mapping[str, str]],
    *,
    base_time: datetime | None = None,
) -> SeededHistory:
    """Build synchronized imported log entries and LangGraph messages for a reference prefix.

    Every prior user and assistant turn is reduced through the production conversation
    log reducer with imported=True so the conversation remains IDLE with zero unsettled
    waking entries while turns_before() and the Comms checkpoint both see the exact history.
    """
    start_at = base_time or (
        datetime.now(UTC) - timedelta(seconds=max(len(prefix_turns) * 2 + 5, 10))
    )
    state = EMPTY_LOG_STATE
    entries: list[LoggedEntry] = []
    checkpoint_messages: list[AnyMessage] = []
    pending_user_ids: list[str] = []
    pending_user_seqs: list[int] = []
    last_user_seq = 0

    for idx, turn in enumerate(prefix_turns, start=1):
        role = str(turn.get("role") or "").strip().lower()
        content = str(turn.get("content") or "").strip()
        if role not in {"user", "assistant"}:
            raise ValueError(f"unsupported reference turn role {role!r} at index {idx}")
        if not content:
            raise ValueError(f"empty reference turn content for role {role!r} at index {idx}")
        turn_at = start_at + timedelta(seconds=idx * 2)
        if role == "user":
            entry_id = f"mc-seed-{idx}-user"
            state, logged = _append_seed_entry(
                state,
                entries,
                UserMessage(
                    id=entry_id, text=content, surface=ConversationSource.WEB, imported=True
                ),
                turn_at,
            )
            pending_user_ids.append(entry_id)
            pending_user_seqs.append(logged.seq)
            last_user_seq = logged.seq
            checkpoint_messages.append(
                HumanMessage(
                    content=f"{MESSAGE_HANDLE.format(seq=logged.seq)}{content}",
                    id=entry_message_id(entry_id),
                    additional_kwargs={LOG_SEQ: logged.seq},
                )
            )
            continue

        reply_id = f"mc-seed-reply-{idx}"
        state, _ = _append_seed_entry(
            state,
            entries,
            Reply(
                id=f"mc-seed-{idx}-reply",
                reply_id=reply_id,
                attempt_id=f"mc-seed-{idx}",
                text=content,
                imported=True,
            ),
            turn_at,
        )
        state, _ = _append_seed_entry(
            state,
            entries,
            ReplySettled(
                id=f"mc-seed-{idx}-settled",
                reply_id=reply_id,
                outcome=ReplyOutcome.ANSWERED,
                answers=tuple(pending_user_ids),
                through=last_user_seq,
                quote_target=None,
                imported=True,
                answered_seqs=tuple(pending_user_seqs) or None,
            ),
            turn_at + timedelta(milliseconds=100),
        )
        pending_user_ids.clear()
        pending_user_seqs.clear()
        checkpoint_messages.append(AIMessage(content=content, id=f"mc-seed-ai-{idx}"))

    return SeededHistory(
        entries=tuple(entries),
        state=state,
        checkpoint_messages=tuple(checkpoint_messages),
    )


def _entry_row_params(
    conversation_id: str,
    user_id: str,
    logged: LoggedEntry,
) -> tuple[object, ...]:
    vals = content_values(logged)
    text_val = vals.get("text")
    tool_data = vals.get("tool_data")
    return (
        new_object_id(),
        conversation_id,
        user_id,
        logged.seq,
        logged.entry.id,
        logged.at,
        vals.get("revision"),
        vals["kind"],
        text_val if isinstance(text_val, str) else None,
        vals.get("reply_id"),
        vals.get("task_id"),
        vals.get("approval_id"),
        bool(vals.get("pinned") or False),
        json.dumps(tool_data) if isinstance(tool_data, list) else None,
        json.dumps(vals["body"]),
    )


def _seed_checkpoint_graph() -> StateGraph[State]:  # ty: ignore[invalid-type-arguments]
    """Build a minimal StateGraph matching GAIA's DeltaChannel messages schema for seeding."""
    builder = StateGraph(State)  # ty: ignore[invalid-argument-type]
    builder.add_node("end_graph_hooks", lambda state: state)
    builder.set_entry_point("end_graph_hooks")
    builder.add_edge("end_graph_hooks", END)
    return builder


def _seed_reference_history_sync(
    postgres_url: str,
    conversation_id: str,
    prefix_turns: Sequence[Mapping[str, str]],
) -> SeededHistorySummary:
    """Persist reference prefix turns to Postgres conversation_entries and LangGraph checkpoints."""
    from langgraph.checkpoint.postgres import PostgresSaver
    import psycopg

    seeded = build_seeded_history(prefix_turns)
    if not seeded.entries:
        return SeededHistorySummary(
            seeded_turns=0, log_entries=0, log_head=0, checkpoint_messages=0
        )

    with psycopg.connect(postgres_url, connect_timeout=10) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT user_id, log_head FROM conversations WHERE conversation_id = %s",
                (conversation_id,),
            )
            row = cur.fetchone()
            if row is None:
                raise RuntimeError(
                    f"conversation {conversation_id!r} not found in Postgres for history seeding"
                )
            user_id = str(row[0])
            existing_head = int(row[1] or 0)
            if existing_head > 0:
                raise RuntimeError(
                    f"conversation {conversation_id!r} already has log_head={existing_head}"
                )
            cur.executemany(
                """
                INSERT INTO conversation_entries (
                    id, conversation_id, user_id, seq, entry_id, at,
                    revision, kind, text, reply_id, task_id, approval_id,
                    pinned, tool_data, body
                ) VALUES (
                    %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s, %s,
                    %s, %s::jsonb, %s::jsonb
                )
                """,
                [_entry_row_params(conversation_id, user_id, logged) for logged in seeded.entries],
            )
            cur.execute(
                """
                UPDATE conversations
                SET log_head = %s,
                    state = %s::jsonb,
                    activity_at = %s
                WHERE conversation_id = %s AND user_id = %s
                """,
                (
                    seeded.state.head,
                    json.dumps(seeded.state.model_dump(mode="json")),
                    seeded.entries[-1].at,
                    conversation_id,
                    user_id,
                ),
            )
            if cur.rowcount != 1:
                raise RuntimeError(
                    f"failed to update conversation head for {conversation_id!r} (rowcount={cur.rowcount})"
                )
        conn.commit()

    with PostgresSaver.from_conn_string(postgres_url) as saver:
        compiled = _seed_checkpoint_graph().compile(checkpointer=saver)
        # Attribute the seed update to end_graph_hooks so snapshot.next is empty
        # and the live final turn enters Comms cleanly at the agent entry node.
        compiled.update_state(
            {"configurable": {"thread_id": conversation_id}},
            {"messages": list(seeded.checkpoint_messages)},
            as_node="end_graph_hooks",
        )

    return SeededHistorySummary(
        seeded_turns=len(prefix_turns),
        log_entries=len(seeded.entries),
        log_head=seeded.state.head,
        checkpoint_messages=len(seeded.checkpoint_messages),
    )


async def seed_reference_history(
    conversation_id: str,
    prefix_turns: Sequence[Mapping[str, str]],
    *,
    postgres_url: str | None = None,
) -> SeededHistorySummary:
    """Seed reference_conversation[:-1] into Postgres conversation_entries and LangGraph checkpoints."""
    if not prefix_turns:
        return SeededHistorySummary(
            seeded_turns=0, log_entries=0, log_head=0, checkpoint_messages=0
        )
    db_url = postgres_url if postgres_url is not None else os.environ.get("POSTGRES_URL", "")
    db_url = db_url.strip()
    if not db_url:
        raise RuntimeError(
            "MULTICHALLENGE_MODE=official requires POSTGRES_URL to seed reference conversation "
            "history into Postgres and LangGraph checkpoints (or set MULTICHALLENGE_MODE=live_replay)"
        )
    return await asyncio.to_thread(
        _seed_reference_history_sync, db_url, conversation_id, prefix_turns
    )


@dataclass(frozen=True)
class TransportHooks:
    """Injectable callbacks for rubric judging, Postgres usage metering, and history seeding."""

    judge_fn: JudgeCallable = grade_multichallenge_response
    usage_fetcher: UsageFetcher = fetch_conversation_usage
    history_seeder: HistorySeeder = seed_reference_history


@dataclass(frozen=True)
class _CaseSpec:
    axis: str
    target_question: str
    pass_criteria: Literal["YES", "NO"]
    turns: list[str]
    reference_conversation: list[dict[str, str]]


@dataclass(frozen=True)
class _DriveResult:
    conversation_id: str
    transcript: list[dict[str, str]]
    all_tool_calls: list[dict[str, object]]
    final_turn_tool_calls: list[dict[str, object]]
    turn_latencies_ms: list[float]
    raw: list[dict[str, object]]
    final_response: str
    seeded_turns: int
    error: str | None


def _extract_case_spec(case: Case) -> _CaseSpec:
    meta = case.expected.get("multichallenge")
    if not isinstance(meta, Mapping):
        raise ValueError(f"{case.id}: missing expected['multichallenge'] metadata")
    axis = normalize_axis(meta.get("axis") or case.expected.get("category"))
    target_question = _as_clean_str(meta.get("target_question"))
    if not target_question:
        raise ValueError(f"{case.id}: missing target_question")
    pass_criteria = normalize_binary_label(
        meta.get("pass_criteria"), field_name=f"{case.id}.pass_criteria"
    )
    turns = turns_for(case)
    if not turns:
        raise ValueError(f"{case.id}: case has no user turns")
    raw_ref = case.setup.get("reference_conversation")
    reference_conversation = (
        parse_conversation_turns(raw_ref)
        if raw_ref is not None
        else [{"role": "user", "content": turn} for turn in turns]
    )
    if reference_conversation[-1]["role"] != "user":
        raise ValueError(f"{case.id}: reference_conversation must end with a user turn")
    return _CaseSpec(
        axis=axis,
        target_question=target_question,
        pass_criteria=pass_criteria,
        turns=turns,
        reference_conversation=reference_conversation,
    )


class MultiChallengeTransport:
    """Live chat transport supporting official reference-prefix seeding and live_replay modes."""

    def __init__(
        self,
        *,
        api_base: str | None = None,
        turn_options: TurnOptions | None = None,
        mode: MultiChallengeMode | None = None,
        hooks: TransportHooks | None = None,
    ) -> None:
        self._api_base_override = api_base.rstrip("/") if api_base else None
        self._mode_override = mode
        self.turn_options = turn_options or TurnOptions(
            timeout=DEFAULT_TURN_TIMEOUT_S,
            wait_for_work=True,
            delivery_wait_seconds=DEFAULT_DELIVERY_WAIT_S,
        )
        self._hooks = hooks or TransportHooks()
        self._timeout = httpx.Timeout(connect=15.0, read=900.0, write=30.0, pool=15.0)

    @property
    def api_base(self) -> str:
        """The target GAIA API base URL."""
        return self._api_base_override or api_base_url()

    @property
    def mode(self) -> MultiChallengeMode:
        """Active MultiChallenge protocol mode (official or live_replay)."""
        return self._mode_override or multichallenge_mode()

    def case_email(self, case: Case) -> str:
        """Return a fresh, isolated dev user email for one MultiChallenge instance."""
        return f"delivered+multichallenge-{case.id[:36]}-{uuid.uuid4().hex[:8]}@resend.dev"

    async def _cleanup_user(self, client: httpx.AsyncClient, base: str, email: str) -> None:
        with contextlib.suppress(Exception):
            await client.delete(f"{base}/api/v1/dev/users/{email}", timeout=15.0)

    async def _prepare_conversation_turns(
        self,
        conversation_id: str,
        spec: _CaseSpec,
        mode: MultiChallengeMode,
        raw: list[dict[str, object]],
    ) -> tuple[list[dict[str, str]], list[str], int]:
        if mode == MODE_LIVE_REPLAY:
            return [], list(spec.turns), 0
        prefix = spec.reference_conversation[:-1]
        final_user_turn = spec.reference_conversation[-1]["content"]
        if not prefix:
            return [], [final_user_turn], 0
        seeded = await self._hooks.history_seeder(conversation_id, prefix)
        raw.append({"type": "seeded_history", **seeded})
        transcript = [{"role": msg["role"], "content": msg["content"]} for msg in prefix]
        return transcript, [final_user_turn], seeded["seeded_turns"]

    async def _drive_conversation(
        self,
        client: httpx.AsyncClient,
        base: str,
        case: Case,
        spec: _CaseSpec,
        mode: MultiChallengeMode,
    ) -> _DriveResult:
        conversation_id = await open_conversation(client, base, description=case.ticket)
        raw: list[dict[str, object]] = [
            {"type": "conversation", "conversation_id": conversation_id, "mode": mode}
        ]
        transcript, live_turns, seeded_turns = await self._prepare_conversation_turns(
            conversation_id, spec, mode, raw
        )
        all_tool_calls: list[dict[str, object]] = []
        final_turn_tool_calls: list[dict[str, object]] = []
        turn_latencies_ms: list[float] = []
        final_response = ""
        error: str | None = None

        for turn_index, turn_text in enumerate(live_turns, start=1):
            turn_started = time.monotonic()
            turn = await read_turn(client, base, turn_text, conversation_id, self.turn_options)
            turn_ms = round((time.monotonic() - turn_started) * 1000.0, 1)
            turn_latencies_ms.append(turn_ms)

            response_text = compose_turn_response(turn)
            calls = _extract_turn_tools(turn)
            transcript.append({"role": "user", "content": turn_text})
            if response_text:
                transcript.append({"role": "assistant", "content": response_text})
            all_tool_calls.extend(calls)
            final_turn_tool_calls = calls
            final_response = response_text
            raw.append(
                {
                    "type": "turn",
                    "turn": turn_index,
                    "duration_ms": turn_ms,
                    "delegated": turn.delegated,
                    "undelivered": turn.undelivered,
                    "tool_count": len(calls),
                    "response_chars": len(response_text),
                    "error": turn.error,
                }
            )
            if turn.error:
                error = f"turn {turn_index} error: {turn.error}"
                break
            if turn.undelivered:
                error = f"turn {turn_index} delegated work undelivered within budget"
                break

        return _DriveResult(
            conversation_id=conversation_id,
            transcript=transcript,
            all_tool_calls=all_tool_calls,
            final_turn_tool_calls=final_turn_tool_calls,
            turn_latencies_ms=turn_latencies_ms,
            raw=raw,
            final_response=final_response,
            seeded_turns=seeded_turns,
            error=error,
        )

    async def _grade_final_response(
        self,
        spec: _CaseSpec,
        transcript: Sequence[Mapping[str, str]],
        final_response: str,
        raw: list[dict[str, object]],
    ) -> JudgeOutcome:
        verdict = await self._hooks.judge_fn(
            transcript, final_response, spec.target_question, spec.axis
        )
        passed = score_verdict(verdict.verdict, spec.pass_criteria) >= 0.5
        judge_outcome = JudgeOutcome(
            verdict=verdict.verdict,
            pass_criteria=spec.pass_criteria,
            passed=passed,
            reasoning=verdict.reasoning,
            target_question=spec.target_question,
        )
        raw.append({"type": "judge", **judge_outcome})
        return judge_outcome

    async def run(
        self,
        case: Case,
        cfg: EvalConfig,
        tracker: EvalCostTracker,
        provider: ProviderConfig,
    ) -> CaseRun:
        """Execute one MultiChallenge instance under the configured mode and grade its reply."""
        del cfg
        spec = _extract_case_spec(case)
        mode = self.mode
        deadline = float(os.environ.get("EVALS_CASE_TIMEOUT_S", str(DEFAULT_CASE_TIMEOUT_S)))
        base = self.api_base
        email = self.case_email(case)
        start = time.monotonic()

        try:
            await provision(base, email)
        except Exception as exc:
            raise ProviderError(provider.name, f"dev user provisioning failed: {exc}") from exc

        result = _DriveResult(
            conversation_id="",
            transcript=[],
            all_tool_calls=[],
            final_turn_tool_calls=[],
            turn_latencies_ms=[],
            raw=[],
            final_response="",
            seeded_turns=0,
            error=None,
        )
        usage: ConversationUsage | None = None

        try:
            async with (
                asyncio.timeout(deadline),
                httpx.AsyncClient(
                    headers={DEV_USER_HEADER: email},
                    cookies={"dev_bypass_user": email},
                    timeout=self._timeout,
                ) as client,
            ):
                try:
                    result = await self._drive_conversation(client, base, case, spec, mode)
                    if result.conversation_id:
                        # Query llm_calls before deleting the throwaway dev user
                        # because llm_calls.user_id has ON DELETE CASCADE.
                        usage = await self._hooks.usage_fetcher(result.conversation_id)
                finally:
                    await self._cleanup_user(client, base, email)
        except TimeoutError:
            result = _DriveResult(
                conversation_id=result.conversation_id,
                transcript=result.transcript,
                all_tool_calls=result.all_tool_calls,
                final_turn_tool_calls=result.final_turn_tool_calls,
                turn_latencies_ms=result.turn_latencies_ms,
                raw=result.raw,
                final_response=result.final_response,
                seeded_turns=result.seeded_turns,
                error=f"case timed out after {deadline:.0f}s",
            )
        except httpx.HTTPError as exc:
            raise ProviderError(provider.name, f"live chat transport failed: {exc}") from exc
        except RuntimeError as exc:
            raise ProviderError(provider.name, f"reference history seeding failed: {exc}") from exc

        tokens_in, tokens_out, usage_end_state = _record_usage(
            usage=usage,
            transcript=result.transcript,
            raw=result.raw,
            tracker=tracker,
            provider_name=provider.name,
        )

        end_state: dict[str, object] = {
            "axis": spec.axis,
            "mode": mode,
            "conversation_id": result.conversation_id,
            "seeded_turns": result.seeded_turns,
            "turns_sent": len(result.turn_latencies_ms),
            "turn_latencies_ms": result.turn_latencies_ms,
            "final_response": result.final_response,
            **usage_end_state,
        }

        error = result.error
        if not error and not result.final_response:
            error = "assistant returned an empty final response"
        if not error:
            end_state["judge"] = await self._grade_final_response(
                spec, result.transcript, result.final_response, result.raw
            )

        return CaseRun(
            case_id=case.id,
            provider=provider.name,
            model=provider.model,
            messages=result.transcript,
            tool_calls=result.all_tool_calls,
            final_turn_tool_calls=result.final_turn_tool_calls,
            end_state=end_state,
            text=result.final_response,
            raw=result.raw,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            duration_s=time.monotonic() - start,
            error=error,
        )


def _record_usage(
    *,
    usage: ConversationUsage | None,
    transcript: Sequence[Mapping[str, str]],
    raw: list[dict[str, object]],
    tracker: EvalCostTracker,
    provider_name: str,
) -> tuple[int, int, dict[str, object]]:
    if usage is not None:
        tokens_in = usage["input_tokens"]
        tokens_out = usage["output_tokens"]
        tracker.add_manual(provider_name, tokens_in, tokens_out)
        wire = _build_wire_summary(usage)
        raw.append({"type": "usage", "estimated": False, **usage})
        raw.append({"type": "wire", **wire})
        return tokens_in, tokens_out, {"usage": dict(usage), "wire": wire}

    user_text = " ".join(m["content"] for m in transcript if m.get("role") == "user")
    asst_text = " ".join(m["content"] for m in transcript if m.get("role") == "assistant")
    tokens_in = estimate_tokens(user_text) if user_text else 0
    tokens_out = estimate_tokens(asst_text) if asst_text else 0
    raw.append(
        {
            "type": "usage",
            "estimated": True,
            "input_tokens": tokens_in,
            "output_tokens": tokens_out,
            "note": "Postgres llm_calls unavailable; estimated via core.cost.estimate_tokens",
        }
    )
    return tokens_in, tokens_out, {}


# ---------------------------------------------------------------------------
# Suite registration & per-axis reporting.
# ---------------------------------------------------------------------------


@register_suite("multichallenge")
class MultiChallengeSuite(Suite):
    """MultiChallenge benchmark suite over GAIA's real multi-turn chat pipeline."""

    name = "multichallenge"
    project = "gaia-multichallenge"
    label = "MultiChallenge"

    EXTRA_GATES: ClassVar[ExtraGates] = {GATE_NAME: SELF_SCORED}

    def __init__(
        self,
        cfg: EvalConfig,
        *,
        cache_path: Path = CACHE_PATH,
        transport: MultiChallengeTransport | None = None,
    ) -> None:
        del cfg
        self._cache_path = cache_path
        self._cases: list[Case] | None = None
        self._transport = transport or MultiChallengeTransport()

    @override
    def load_cases(self, cfg: EvalConfig) -> list[Case]:
        del cfg
        if self._cases is None:
            rows = load_dataset_rows(self._cache_path)
            parsed = parse_dataset_rows(rows)
            stratified = stratify_by_axis(parsed)
            filtered = filter_cases(
                stratified,
                raw_ids=os.environ.get("MULTICHALLENGE_CASE_IDS"),
                raw_axes=os.environ.get("MULTICHALLENGE_AXES"),
            )
            for case in filtered:
                validate_gates(self.name, case.id, case.gates, self.EXTRA_GATES)
            self._print_load_report(filtered)
            self._cases = filtered
        return self._cases

    def _print_load_report(self, cases: Sequence[Case]) -> None:
        counts = Counter(str(case.expected.get("category", "?")) for case in cases)
        breakdown = ", ".join(f"{axis}={counts.get(axis, 0)}" for axis in AXES)
        print(
            f"[multichallenge] loaded {len(cases)} cases (mode={self._transport.mode}, {breakdown})"
        )

    @override
    def transport(
        self,
        case: Case,
        cfg: EvalConfig,
        tracker: EvalCostTracker,
        provider: ProviderConfig,
    ) -> Awaitable[CaseRun]:
        return self._transport.run(case, cfg, tracker, provider)

    @override
    def score(self, case: Case, run: CaseRun) -> dict[str, float]:
        del case
        if run.error:
            return {}
        state = run.end_state or {}
        judge_data = state.get("judge")
        if not isinstance(judge_data, Mapping):
            return {GATE_NAME: 0.0}
        verdict = str(judge_data.get("verdict") or "")
        criteria = str(judge_data.get("pass_criteria") or "YES")
        if not verdict:
            return {GATE_NAME: 0.0}
        return {GATE_NAME: score_verdict(verdict, criteria)}

    @override
    def finalize_scorers(self, cfg: EvalConfig) -> list[BaseMetric]:
        del cfg
        return [MultiChallengeMetric()]


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(len(ordered) * pct))
    return ordered[idx]


def summarize_by_axis(records: Sequence[Mapping[str, object]]) -> dict[str, AxisSummary]:
    """Aggregate pass rate, latency, tokens, and USD cost per MultiChallenge axis."""
    grouped: dict[str, list[Mapping[str, object]]] = {axis: [] for axis in AXES}
    for record in records:
        expected = record.get("expected")
        expected_cat = expected.get("category") if isinstance(expected, Mapping) else None
        axis = str(record.get("category") or expected_cat or "unknown")
        grouped.setdefault(axis, []).append(record)

    summaries: dict[str, AxisSummary] = {}
    for axis, items in grouped.items():
        if not items and axis not in AXES:
            continue
        passed = sum(1 for r in items if r.get("status") == "passed")
        errored = sum(1 for r in items if r.get("status") == "errored")
        graded = len(items) - errored
        failed = max(0, graded - passed)
        durations = [float(cast("float | int", r.get("duration_s") or 0.0)) for r in items]
        tokens_in = 0
        tokens_out = 0
        cached_tokens = 0
        cost_usd = 0.0
        for r in items:
            tok = r.get("tokens")
            if isinstance(tok, Mapping):
                tokens_in += int(cast("int | float", tok.get("input") or 0))
                tokens_out += int(cast("int | float", tok.get("output") or 0))
            end_state = r.get("end_state")
            usage = end_state.get("usage") if isinstance(end_state, Mapping) else None
            if isinstance(usage, Mapping):
                cached_tokens += int(cast("int | float", usage.get("cached_tokens") or 0))
                cost_usd += float(cast("float | int", usage.get("cost_usd") or 0.0))
            else:
                wire = r.get("wire")
                if isinstance(wire, Mapping):
                    cached_tokens += int(cast("int | float", wire.get("cached") or 0))
                    cost_usd += float(cast("float | int", wire.get("usd") or 0.0))
        summaries[axis] = AxisSummary(
            axis=axis,
            total=len(items),
            graded=graded,
            passed=passed,
            failed=failed,
            errored=errored,
            pass_rate=(passed / graded) if graded else 0.0,
            avg_duration_s=round(sum(durations) / len(durations), 2) if durations else 0.0,
            p50_duration_s=round(_percentile(durations, 0.5), 2),
            input_tokens=tokens_in,
            output_tokens=tokens_out,
            cached_tokens=cached_tokens,
            cost_usd=round(cost_usd, 6),
        )
    return summaries


def format_axis_summary(records: Sequence[Mapping[str, object]]) -> str:
    """Render a compact multi-axis pass rate, latency, token, and cost table."""
    by_axis = summarize_by_axis(records)
    lines = [
        "AXIS                        PASS       RATE    AVG_S   P50_S      IN_TOK   OUT_TOK      USD",
        "-" * 91,
    ]
    tot_passed = tot_graded = tot_err = tot_in = tot_out = 0
    tot_usd = 0.0
    all_durations: list[float] = []
    for axis in AXES:
        row = by_axis[axis]
        tot_passed += row["passed"]
        tot_graded += row["graded"]
        tot_err += row["errored"]
        tot_in += row["input_tokens"]
        tot_out += row["output_tokens"]
        tot_usd += row["cost_usd"]
        err_suffix = f" (!{row['errored']})" if row["errored"] else ""
        lines.append(
            f"{axis:<27} {row['passed']:>2}/{row['graded']:<2}{err_suffix:<4} "
            f"{row['pass_rate'] * 100:>6.1f}%  {row['avg_duration_s']:>6.1f}s "
            f"{row['p50_duration_s']:>6.1f}s  {row['input_tokens']:>10,} {row['output_tokens']:>9,} "
            f"${row['cost_usd']:>7.4f}"
        )
    for r in records:
        all_durations.append(float(cast("float | int", r.get("duration_s") or 0.0)))
    overall_rate = (tot_passed / tot_graded * 100.0) if tot_graded else 0.0
    avg_d = (sum(all_durations) / len(all_durations)) if all_durations else 0.0
    p50_d = _percentile(all_durations, 0.5)
    err_suffix = f" (!{tot_err})" if tot_err else ""
    lines.append("-" * 91)
    lines.append(
        f"{'OVERALL':<27} {tot_passed:>2}/{tot_graded:<2}{err_suffix:<4} "
        f"{overall_rate:>6.1f}%  {avg_d:>6.1f}s {p50_d:>6.1f}s  "
        f"{tot_in:>10,} {tot_out:>9,} ${tot_usd:>7.4f}"
    )
    return "\n".join(lines)
