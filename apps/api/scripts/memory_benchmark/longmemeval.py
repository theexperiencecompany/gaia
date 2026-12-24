"""LongMemEval benchmark runner against the real GAIA memory pipeline.

Replays each question's chats through memory_engine.retain (real extraction and
reconciliation, each on its own date), then answers from recall, journal and transcript
results only. Answering uses the paper's prompt and grading its prompts and judge
(longmemeval_official.py). Every memory model and embedding call is cached on disk
(replay.py), and graded questions are kept in --results, so an interrupted run resumes.

    uv run python -m scripts.memory_benchmark.longmemeval \\
        --dataset longmemeval_s_cleaned.json --results results/after.jsonl

Report longmemeval_s: the oracle file holds only the chats with the answer, so it barely
tests retrieval. Tune on --split dev, never on the questions you report.
"""

import argparse
import asyncio
from collections import Counter, defaultdict
from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
import random
import sys
from typing import TypedDict, cast, override

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import HumanMessage
from langchain_core.outputs import LLMResult
from pydantic import BaseModel, Field

from app.agents.llm.client import register_llm_providers
from app.agents.tools.memory_tools import chat_note
from app.constants.memory import MemorySourceType
from app.db.postgresql import init_postgresql_engine
from app.memory.chat_index import index_chat
from app.memory.engine import memory_engine
from app.memory.extraction import _invoke_structured
from app.memory.mappers import entry_to_note
from scripts.memory_benchmark.dataset import LmeItem, LmeTurn
from scripts.memory_benchmark.extraction_meter import meter_extraction

from .longmemeval_official import ABSTENTION_SUFFIX, ANSWER_PROMPT, judge
from .replay import (
    DEFAULT_CACHE_PATH,
    ReplayCache,
    scored_model,
    set_benchmark_now,
)
from .users import benchmark_user_id, create_chat, create_user, delete_user

_DATE_FORMAT = "%Y/%m/%d %H:%M"

# gemini-3.1-flash-lite's list price, $/1M tokens. Raise it before scoring a dearer model:
# --max-usd stops the run on this estimate.
_USD_PER_1M_INPUT = 0.25
_USD_PER_1M_OUTPUT = 1.50


class Graded(TypedDict):
    """One graded question, as a line of the results file holds it."""

    question_id: str
    question_type: str
    hypothesis: str
    correct: bool


class CostMeter(BaseCallbackHandler):
    """Accumulates token spend across every memory LLM call and trips a budget.

    Attached to the memory module's silent config so it captures all four call
    types (extraction, reconcile, answer, judge). When projected cost crosses
    max_usd it flips exceeded — the run loop checks this between
    questions and stops, so the run can never blow past the budget.
    """

    def __init__(self, max_usd: float) -> None:
        self.max_usd = max_usd
        self.input_tokens: int = 0
        self.output_tokens: int = 0
        self._exceeded = False
        self.served: Counter[str] = Counter()

    def exceeded(self) -> bool:
        return self._exceeded

    @property
    def cost_usd(self) -> float:
        return (
            self.input_tokens / 1_000_000 * _USD_PER_1M_INPUT
            + self.output_tokens / 1_000_000 * _USD_PER_1M_OUTPUT
        )

    @override
    def on_llm_end(self, response: LLMResult, **_kwargs: object) -> None:
        usage = (response.llm_output or {}).get("usage_metadata") or (
            response.llm_output or {}
        ).get("token_usage")
        for generations in response.generations:
            for gen in generations:
                message = getattr(gen, "message", None)
                self.served[str(getattr(message, "response_metadata", {}).get("model_name"))] += 1
                meta = getattr(message, "usage_metadata", None)
                if meta:
                    self.input_tokens += meta.get("input_tokens", 0)
                    self.output_tokens += meta.get("output_tokens", 0)
                    usage = None  # counted from message; skip llm_output fallback
        if usage:
            self.input_tokens += usage.get("input_tokens", usage.get("prompt_tokens", 0))
            self.output_tokens += usage.get("output_tokens", usage.get("completion_tokens", 0))
        if self.cost_usd >= self.max_usd:
            self._exceeded = True


class _Answer(BaseModel):
    answer: str = Field(description="The whole answer, worked out step by step.")


def _parse_date(raw: str) -> datetime:
    cleaned = " ".join(part for part in raw.split() if not part.startswith("("))
    return datetime.strptime(cleaned, _DATE_FORMAT).replace(tzinfo=UTC)


async def _answer(item: LmeItem, memories: list[str], user_id: str) -> str:
    """Answer with the paper's own prompt, on the model under test."""
    prompt = ANSWER_PROMPT.format(
        history="\n\n".join(memories), date=item["question_date"], question=item["question"]
    )
    result = await _invoke_structured(
        _Answer, [HumanMessage(content=prompt)], operation="lme_answer", user_id=user_id
    )
    if result is None:
        raise RuntimeError(f"no answer from the model for {item['question_id']}")
    return result.answer


async def _ingest(user_id: str, item: LmeItem) -> None:
    """Replay the question's sessions in the order they happened, each as its own conversation."""
    sessions = sorted(
        zip(item["haystack_dates"], item["haystack_sessions"], strict=True),
        key=lambda pair: _parse_date(pair[0]),
    )
    await create_user(user_id)
    for index, (date_raw, session) in enumerate(sessions):
        at = _parse_date(date_raw)
        messages = [
            {"role": turn["role"], "content": turn["content"]}
            for turn in session
            if turn.get("content")
        ]
        if not messages:
            continue
        conversation_id = f"{user_id}-{index}"
        await create_chat(user_id, conversation_id, messages, at)
        set_benchmark_now(at)
        await index_chat(conversation_id, user_id)
        await memory_engine.retain(
            user_id,
            messages,
            source_type=MemorySourceType.CONVERSATION,
            conversation_id=conversation_id,
            now=at,
        )


def _whole_haystack(item: LmeItem) -> list[str]:
    """Return every session in full: what the answerer scores when memory loses nothing."""
    return [
        f"(conversation on {date_raw})\n"
        + "\n".join(f"{turn['role']}: {turn['content']}" for turn in session)
        for date_raw, session in zip(item["haystack_dates"], item["haystack_sessions"], strict=True)
    ]


async def _remembered(user_id: str, item: LmeItem) -> list[str]:
    """Return what memory recalls for the question, as the notes an agent would be shown."""
    # Higher limit than a normal chat turn: counting / multi-session
    # questions ("how many appointments did I have") need every matching
    # instance retrieved, not just the top few.
    recall = await memory_engine.recall(user_id, item["question"], limit=20)
    episode_hits = await memory_engine.recall_episodes(user_id, item["question"], limit=12)
    chats = await memory_engine.recall_chats(user_id, item["question"])
    return (
        [entry_to_note(m) for m in recall.memories]
        + [f"(journal {hit.date.isoformat()}) {hit.text}" for hit in episode_hits[:12]]
        + [chat_note(chat) for chat in chats]
    )


async def _run_question(
    item: LmeItem, index: int, total: int, *, diagnose: bool = False, full_context: bool = False
) -> tuple[str, bool, str]:
    user_id = benchmark_user_id(f"lme-{item['question_id']}")
    qtype = item["question_type"]
    try:
        if full_context:
            notes = _whole_haystack(item)
        else:
            await _ingest(user_id, item)
            set_benchmark_now(_parse_date(item["question_date"]))
            notes = await _remembered(user_id, item)
        shown, total_evidence = _evidence_shown(item["haystack_sessions"], notes)
        model_answer = await _answer(item, notes, user_id)
        correct = await judge(item, model_answer)
        print(
            f"[{index + 1}/{total}] {'OK ' if correct else 'MISS'} {qtype:26} "
            f"[{shown}/{total_evidence}] q={item['question'][:90]!r} -> {model_answer[-160:]!r} (gold {str(item['answer'])[:80]!r})",
            flush=True,
        )
        if diagnose and not correct and not full_context:
            await _print_diagnosis(user_id, item, notes)
        return qtype, correct, model_answer
    finally:
        await delete_user(user_id)


def _evidence_shown(sessions: list[list[LmeTurn]], notes: list[str]) -> tuple[int, int]:
    """Return how many of the turns that hold the answer reached the answerer word for word, of how many."""
    evidence = [
        turn["content"] for session in sessions for turn in session if turn.get("has_answer")
    ]
    shown = "\n".join(notes)
    probe = 80
    return (
        sum(
            any(
                text[start : start + probe] in shown
                for start in range(0, max(len(text) - probe, 1), probe)
            )
            for text in evidence
        ),
        len(evidence),
    )


async def _print_diagnosis(user_id: str, item: LmeItem, notes: list[str]) -> None:
    """Show where a missed answer was lost: never stored, stored but not recalled, or misread."""
    stored = await memory_engine.list_memories(user_id, page=1, page_size=200)
    shown, total = _evidence_shown(item["haystack_sessions"], notes)
    print(
        f"    DIAG evidence quoted {shown}/{total}, {stored.total_count} facts stored", flush=True
    )
    for session_date, session in zip(
        item["haystack_dates"], item["haystack_sessions"], strict=True
    ):
        for turn in session:
            if turn.get("has_answer"):
                quoted = _evidence_shown([[turn]], notes)[0]
                print(
                    f"      {'seen' if quoted else 'LOST'} {session_date} {turn['role']}: "
                    f"{turn['content'][:260]!r}",
                    flush=True,
                )
    for memory in stored.memories[:14]:
        print(f"      fact {entry_to_note(memory)[:200]}", flush=True)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run LongMemEval against the memory engine.")
    parser.add_argument("--dataset", required=True, help="Path to longmemeval_*.json")
    parser.add_argument(
        "--results",
        type=Path,
        required=True,
        help="JSONL of graded questions, in the official hypothesis format; a rerun resumes it",
    )
    parser.add_argument("--num", type=int, default=0, help="How many questions; 0 runs them all")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument(
        "--split", choices=["dev", "test", "all"], default="all", help="Which half to sample from"
    )
    parser.add_argument(
        "--distractors",
        type=int,
        default=0,
        help="Sessions from other questions to mix into each haystack",
    )
    parser.add_argument(
        "--cache",
        type=Path,
        default=DEFAULT_CACHE_PATH,
        help="Where paid-for model and embedding answers are kept between runs",
    )
    parser.add_argument("--types", help="Comma-separated question types to include")
    parser.add_argument(
        "--full-context",
        action="store_true",
        help="Answer from the whole haystack instead of memory: the score memory could reach",
    )
    parser.add_argument(
        "--diagnose", action="store_true", help="Classify each miss (extraction/retrieval/answer)"
    )
    parser.add_argument(
        "--max-usd",
        type=float,
        default=2.0,
        help="Hard cost ceiling — abort before exceeding this (conservative pricing).",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=16,
        help="How many questions to run in parallel.",
    )
    return parser.parse_args()


def _sample(args: argparse.Namespace) -> list[LmeItem]:
    """Return the questions to run: all of them, or a seeded sample that keeps the types' shares."""
    # operator-run benchmark reading the dataset file the operator names; no trust boundary crossed
    data = cast(
        "list[LmeItem]",
        json.loads(Path(args.dataset).read_text()),  # NOSONAR pythonsecurity:S8707
    )
    chosen = [
        item
        for item in data
        if (args.split == "all" or _split_of(str(item["question_id"])) == args.split)
        and (not args.types or item["question_type"] in args.types.split(","))
    ]
    # Seeded for a repeatable benchmark, not a security context.
    random.Random(args.seed).shuffle(chosen)  # NOSONAR python:S2245
    if args.num:
        chosen = chosen[: args.num]
    if args.distractors:
        chosen = [_with_distractors(item, data, args.distractors) for item in chosen]
    return chosen


def _split_of(question_id: str) -> str:
    """Return the half a question always belongs to, whatever is sampled with it."""
    return "dev" if hashlib.sha256(question_id.encode()).digest()[0] % 2 else "test"


def _with_distractors(item: LmeItem, data: list[LmeItem], count: int) -> LmeItem:
    """Return the question with count sessions of other questions mixed in, dated around its own."""
    rng = random.Random(str(item["question_id"]))  # NOSONAR python:S2245
    others = rng.sample([other for other in data if other is not item], count)
    # Unmarked: another question's evidence is not this one's.
    unmarked = [
        [
            LmeTurn(role=turn["role"], content=turn["content"])
            for turn in rng.choice(other["haystack_sessions"])
        ]
        for other in others
    ]
    return {
        **item,
        "haystack_sessions": [*item["haystack_sessions"], *unmarked],
        "haystack_dates": [
            *item["haystack_dates"],
            *(rng.choice(item["haystack_dates"]) for _ in others),
        ],
    }


def _print_scores(results: list[Graded], asked: int, meter: CostMeter) -> None:
    """Print the accuracy per question type the way the paper reports it, and what the run cost."""
    scores: dict[str, list[bool]] = defaultdict(list)
    for result in results:
        scores[result["question_type"]].append(result["correct"])
    if len(results) < asked:
        print(
            f"\n!! PARTIAL: {asked - len(results)} of {asked} not graded. Run it again to finish."
        )
    print("\n=== LONGMEMEVAL RESULTS ===")
    for qtype in sorted(scores):
        marks = scores[qtype]
        print(f"  {qtype:28} {sum(marks)}/{len(marks)} = {100 * sum(marks) / len(marks):.1f}%")
    absent = [r["correct"] for r in results if r["question_id"].endswith(ABSTENTION_SUFFIX)]
    if absent:
        print(f"  {'(of which unanswerable)':28} {sum(absent)}/{len(absent)}")
    right = sum(result["correct"] for result in results)
    average = sum(sum(marks) / len(marks) for marks in scores.values()) / max(len(scores), 1)
    print(f"  {'OVERALL':28} {right}/{len(results)} = {100 * right / max(len(results), 1):.1f}%")
    print(f"  {'average of the types':28} {100 * average:.1f}%")
    print(
        f"\n  Spend: ~${meter.cost_usd:.2f} ({meter.input_tokens:,} in / "
        f"{meter.output_tokens:,} out tokens), answered by {dict(meter.served)}"
    )


def _finished(path: Path) -> dict[str, Graded]:
    """Return the graded questions an interrupted run left in path, by id."""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        return {}
    # operator-run benchmark reading where the operator says; no trust boundary crossed
    lines = path.read_text().splitlines()  # NOSONAR pythonsecurity:S8707
    rows = [cast("Graded", json.loads(line)) for line in lines]
    return {row["question_id"]: row for row in rows}


async def main() -> None:
    args = _parse_args()

    init_postgresql_engine()
    register_llm_providers()

    model = await scored_model()
    print(f"Memory model: {model}")
    meter = CostMeter(args.max_usd)
    meter_extraction(meter)
    cache = ReplayCache(args.cache, model=model)

    sample = _sample(args)
    done = _finished(args.results)
    waiting = [item for item in sample if item["question_id"] not in done]
    print(f"{len(sample)} questions, {len(sample) - len(waiting)} already graded\n", flush=True)

    semaphore = asyncio.Semaphore(args.concurrency)

    async def _bounded(index: int, item: LmeItem) -> None:
        async with semaphore:
            # Checked as each starts: questions already running finish past the ceiling.
            if meter.exceeded():
                return
            try:
                qtype, correct, answer = await _run_question(
                    item,
                    index,
                    len(waiting),
                    diagnose=args.diagnose,
                    full_context=args.full_context,
                )
            except Exception as error:  # one question's failure must not lose the others' work
                print(
                    f"ERROR {item['question_id']}: {type(error).__name__}: {error}"[:300],
                    flush=True,
                )
                return
        result: Graded = {
            "question_id": item["question_id"],
            "question_type": qtype,
            "hypothesis": answer,
            "correct": correct,
        }
        done[item["question_id"]] = result
        with args.results.open("a") as out:
            out.write(json.dumps(result) + "\n")

    with cache.install():
        await asyncio.gather(*(_bounded(i, item) for i, item in enumerate(waiting)))
    print(f"\nCache: {cache.hits} answers reused, {cache.misses} paid for")
    asked = {item["question_id"] for item in sample}
    _print_scores([row for key, row in done.items() if key in asked], len(sample), meter)


if __name__ == "__main__":
    asyncio.run(main())
