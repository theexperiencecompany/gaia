"""LongMemEval benchmark runner against the real GAIA memory pipeline.

Replays each question's haystack sessions through memory_engine.retain
(real extraction + reconciliation, timestamped via the now seam), answers
the question from recall, journal and transcript results only, and grades with an
LLM judge. Every model and embedding call is cached on disk (replay.py), so a rerun
pays only for the steps a change reached.

    uv run python -m scripts.memory_benchmark.longmemeval --dataset longmemeval_oracle.json --num 60

Tune on --split dev and report --split test: the two never share a question.
--distractors adds sessions from other questions, without which the oracle dataset
(evidence sessions only) barely tests retrieval. Directional, not a leaderboard
submission: the answerer and the judge are the small model under test.
"""

import argparse
import asyncio
from collections import defaultdict
from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
import random
import sys
from typing import cast, override

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.outputs import LLMResult
from pydantic import BaseModel, Field

from app.agents.llm.client import register_llm_providers
from app.constants.memory import MemorySourceType
from app.db.postgresql import init_postgresql_engine
from app.memory.engine import memory_engine
from app.memory.extraction import _invoke_structured
from app.memory.mappers import entry_to_note
from scripts.memory_benchmark.dataset import LmeItem, LmeTurn
from scripts.memory_benchmark.extraction_meter import meter_extraction

from .replay import (
    DEFAULT_CACHE_PATH,
    ReplayCache,
    scored_model,
    set_benchmark_now,
)
from .users import benchmark_user_id, create_user, delete_user

_DATE_FORMAT = "%Y/%m/%d %H:%M"

# gemini-3.1-flash-lite's list price, $/1M tokens. Raise it before scoring a dearer model:
# --max-usd stops the run on this estimate.
_USD_PER_1M_INPUT = 0.25
_USD_PER_1M_OUTPUT = 1.50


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
    # Field order is the generation order — the model reasons BEFORE answering.
    # Forced chain-of-thought is the single biggest lever for a small model on
    # multi-fact ordering, date comparison, and turning preferences into picks.
    relevant_notes: str = Field(
        description=(
            "List the specific memory notes (with their dates) that bear on this "
            "question. For ordering/'which came first' questions, write them out "
            "sorted by the date the event actually happened. For 'how long ago / "
            "how many days/weeks ago' questions, write the explicit subtraction: "
            "today's date minus the event's date = N days (and N/7 weeks), using the "
            "date the EVENT happened, not when it was mentioned or published."
        )
    )
    answer: str = Field(
        description=(
            "The final answer, derived from relevant_notes. Be concise and concrete. "
            "If the question wants a suggestion, commit to one grounded in the notes. "
            "Use 'I don't know' ONLY if relevant_notes is genuinely empty."
        )
    )


class _Verdict(BaseModel):
    # Reason first, decide second — stops flash-lite from snap literal-matching.
    gold_asserts: str = Field(
        description="In one phrase, the core fact, value, or preference the gold answer asserts."
    )
    model_conveys_it: str = Field(
        description=(
            "Does the model answer convey that same thing (possibly worded differently, "
            "or naming the same entity/event by another description)? Explain briefly."
        )
    )
    correct: bool = Field(description="True if the model answer conveys the gold's core meaning.")


def _parse_date(raw: str) -> datetime:
    cleaned = " ".join(part for part in raw.split() if not part.startswith("("))
    return datetime.strptime(cleaned, _DATE_FORMAT).replace(tzinfo=UTC)


async def _answer(question: str, question_date: str, memories: list[str], user_id: str) -> str:
    context = "\n".join(f"- {m}" for m in memories) or "(no memories found)"
    result = await _invoke_structured(
        _Answer,
        [
            # Static system prompt — all benchmark-derived data (date, memory
            # notes, question) travels in the human message so the privileged
            # prompt is never built from dataset content.
            SystemMessage(
                content=(
                    "Answer the user's question using ONLY the memory notes in the "
                    "user message (extracted from past conversations; bracketed "
                    "dates say when something happened / was mentioned). The user "
                    "message also states today's date. Be concise.\n"
                    "- Use the dates for any 'when / how long ago / which came first' "
                    "arithmetic, and sum or compare quantities across notes for any "
                    "'total / most / higher' question. For dates, use when the event "
                    "actually happened (an [occurred] date or a purchase/booking date), "
                    "NOT when it was merely [mentioned].\n"
                    "- For 'which did I get/do first, X or Y' find the dated note for X "
                    "and for Y, compare the two dates, and name the EARLIER one.\n"
                    "- For 'order / sequence / what came first' questions, gather every "
                    "relevant dated note, sort by date, and list them ALL in that order "
                    "(do not skip any and do not stop at one).\n"
                    "- When notes give conflicting values for the SAME attribute (a "
                    "changed amount, status, job, city), trust the one with the most "
                    "recent date — the world changed; never answer with the stale value.\n"
                    "- For suggestion / recommendation / 'what should I do' questions you "
                    "MUST give a concrete answer grounded in the remembered preferences, "
                    "interests, routines, or plans (e.g. 'you have a 40-min commute and "
                    "like podcasts, so try ...'). NEVER abstain and NEVER refuse for "
                    "missing details like location — work with what the notes provide.\n"
                    "- Only if the notes contain nothing relevant at all, reply exactly "
                    '"I don\'t know".'
                )
            ),
            HumanMessage(
                content=(
                    f"Today is {question_date}.\n\nMEMORY NOTES:\n{context}\n\nQuestion: {question}"
                )
            ),
        ],
        operation="lme_answer",
        user_id=user_id,
    )
    return result.answer if result else "I don't know"


async def _judge(question: str, gold: str, model_answer: str, user_id: str) -> bool:
    result = await _invoke_structured(
        _Verdict,
        [
            SystemMessage(
                content=(
                    "You grade question answering. Decide whether the model answer "
                    "conveys the same information as the gold answer. Grade on MEANING, "
                    "not wording. Mark CORRECT when:\n"
                    "- It states the same fact in different words, or names the same "
                    "entity/event by a different but unambiguous description (e.g. 'the "
                    "Lakers vs Bulls game' == 'an NBA game at the Staples Center'; "
                    "'Acme Corp' == 'the company he works at').\n"
                    "- Dates/quantities match even if partial or rephrased.\n"
                    "- The gold describes the KIND of response the user wants (e.g. 'the "
                    "user would prefer suggestions about podcasts') and the model makes a "
                    "concrete suggestion consistent with that preference.\n"
                    "- The answer contains the correct fact plus extra detail.\n"
                    "Mark INCORRECT only when the model gives a wrong/contradictory value, "
                    "names a different entity, abstains ('I don't know'), or omits the "
                    "asked-for fact. When the core information matches, prefer CORRECT.\n\n"
                    "EXAMPLES:\n"
                    "Gold: 'the user would prefer suggestions about podcasts' | Model: "
                    "'Since you have a long commute, you could listen to podcasts.' -> "
                    "CORRECT (suggestion honors the preference).\n"
                    "Gold: 'an NBA game at the Staples Center' | Model: 'the Lakers vs "
                    "Bulls game' -> CORRECT (same event, different description).\n"
                    "Gold: '$400,000' | Model: '$350,000' -> INCORRECT (wrong value).\n"
                    "Gold: 'Samsung Galaxy S22' | Model: 'I don't know' -> INCORRECT "
                    "(abstained)."
                )
            ),
            HumanMessage(
                content=f"Question: {question}\nGold answer: {gold}\nModel answer: {model_answer}"
            ),
        ],
        operation="lme_judge",
        user_id=user_id,
    )
    return bool(result and result.correct)


async def _ingest(user_id: str, item: LmeItem) -> None:
    """Replay the question's sessions in the order they happened, each as its own conversation."""
    sessions = sorted(
        zip(item["haystack_dates"], item["haystack_sessions"], strict=True),
        key=lambda pair: _parse_date(pair[0]),
    )
    conversation_ids = [f"{user_id}-{index}" for index in range(len(sessions))]
    await create_user(user_id, conversation_ids)
    for conversation_id, (date_raw, session) in zip(conversation_ids, sessions, strict=True):
        messages = [
            {"role": turn["role"], "content": turn["content"]}
            for turn in session
            if turn.get("content")
        ]
        if messages:
            set_benchmark_now(_parse_date(date_raw))
            await memory_engine.retain(
                user_id,
                messages,
                source_type=MemorySourceType.CONVERSATION,
                conversation_id=conversation_id,
                now=_parse_date(date_raw),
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
    transcript_hits = await memory_engine.recall_transcripts(user_id, item["question"])
    return (
        [entry_to_note(m) for m in recall.memories]
        + [f"(journal {hit.date.isoformat()}) {hit.text}" for hit in episode_hits[:12]]
        + [f"(conversation on {date})\n{passage}" for date, passage, _ in transcript_hits]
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
        model_answer = await _answer(item["question"], item["question_date"], notes, user_id)
        correct = await _judge(item["question"], str(item["answer"]), model_answer, user_id)
        print(
            f"[{index + 1}/{total}] {'OK ' if correct else 'MISS'} {qtype:26} "
            f"[{shown}/{total_evidence}] q={item['question'][:90]!r} -> {model_answer[:110]!r} (gold {str(item['answer'])[:80]!r})",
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
    parser.add_argument("--num", type=int, default=50, help="Stratified sample size")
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
    parser.add_argument(
        "--min-accuracy",
        type=float,
        default=0.0,
        help=(
            "Circuit breaker: after --warmup questions, abort if running accuracy "
            "is below this (0 disables). Saves a full run on a config that won't hit target."
        ),
    )
    parser.add_argument(
        "--warmup",
        type=int,
        default=60,
        help="Questions to grade before the --min-accuracy breaker can trip.",
    )
    return parser.parse_args()


def _stratified_sample(args: argparse.Namespace) -> tuple[list[LmeItem], int]:
    """Return the seeded per-type sample of the dataset and how many question types it spans."""
    # operator-run benchmark reading the dataset file the operator names; no trust boundary crossed
    data = cast(
        "list[LmeItem]",
        json.loads(Path(args.dataset).read_text()),  # NOSONAR pythonsecurity:S8707
    )
    by_type: dict[str, list[LmeItem]] = defaultdict(list)
    for item in data:
        if str(item["question_id"]).endswith("_abs"):
            continue  # abstention split needs its own grading protocol
        if args.split != "all" and _split_of(str(item["question_id"])) != args.split:
            continue
        by_type[item["question_type"]].append(item)

    # Deterministic, seeded sampling for reproducible benchmark runs — not a
    # security context, so the stdlib PRNG is the correct tool here.
    rng = random.Random(args.seed)  # NOSONAR python:S2245
    per_type = max(1, args.num // len(by_type))
    if args.types:
        wanted = {t.strip() for t in args.types.split(",")}
        by_type = defaultdict(list, {k: v for k, v in by_type.items() if k in wanted})
        per_type = max(1, args.num // max(len(by_type), 1))

    sample: list[LmeItem] = []
    for items in by_type.values():
        rng.shuffle(items)  # NOSONAR python:S2245
        sample.extend(items[:per_type])
    rng.shuffle(sample)  # NOSONAR python:S2245
    if args.distractors:
        sample = [_with_distractors(item, data, args.distractors) for item in sample]
    return sample, len(by_type)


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


def _print_scores(
    outcomes: list[tuple[str, bool, str]],
    sample: list[LmeItem],
    meter: CostMeter,
    aborted: set[str],
    args: argparse.Namespace,
) -> None:
    """Print the accuracy per question type, and what the run cost."""
    scores: dict[str, list[bool]] = defaultdict(list)
    for qtype, correct, _ in outcomes:
        scores[qtype].append(correct)

    graded = sum(len(v) for v in scores.values())
    if "accuracy" in aborted:
        print("=== LONGMEMEVAL (ABORTED — accuracy breaker) RESULTS ===")
    elif "budget" in aborted or graded < len(sample):
        print(
            f"\n!! Budget ceiling ${args.max_usd:.2f} reached "
            f"(spent ~${meter.cost_usd:.2f}); graded {graded}/{len(sample)}.\n"
        )
        print("=== LONGMEMEVAL (PARTIAL — budget-limited) RESULTS ===")
    else:
        print("\n=== LONGMEMEVAL (oracle subset) RESULTS ===")
    total_correct = total = 0
    for qtype in sorted(scores):
        results = scores[qtype]
        total_correct += sum(results)
        total += len(results)
        print(
            f"  {qtype:28} {sum(results)}/{len(results)} = {100 * sum(results) / len(results):.0f}%"
        )
    print(f"  {'OVERALL':28} {total_correct}/{total} = {100 * total_correct / total:.1f}%")
    print(
        f"\n  Spend: ~${meter.cost_usd:.2f} "
        f"({meter.input_tokens:,} in / {meter.output_tokens:,} out tokens, "
        f"cap ${args.max_usd:.2f})"
    )


async def main() -> None:
    args = _parse_args()

    init_postgresql_engine()
    register_llm_providers()

    model = await scored_model()
    print(f"Memory model: {model}")
    meter = CostMeter(args.max_usd)
    meter_extraction(meter)
    cache = ReplayCache(args.cache, model=model)

    sample, type_count = _stratified_sample(args)
    print(f"Running {len(sample)} questions across {type_count} types...\n", flush=True)

    semaphore = asyncio.Semaphore(args.concurrency)
    tally = {"done": 0, "correct": 0}
    aborted: set[str] = set()

    async def _bounded(index: int, item: LmeItem) -> tuple[str, bool, str] | None:
        # Gate at acquire time so once a ceiling is hit no NEW question starts;
        # in-flight ones finish (a few cents / a few questions of overshoot).
        if meter.exceeded() or "accuracy" in aborted:
            return None
        async with semaphore:
            if meter.exceeded():
                aborted.add("budget")
                return None
            if "accuracy" in aborted:
                return None
            outcome = await _run_question(
                item,
                index,
                len(sample),
                diagnose=args.diagnose,
                full_context=args.full_context,
            )
            tally["done"] += 1
            tally["correct"] += int(outcome[1])
            # Circuit breaker: once past warmup, abort a run that is clearly not
            # going to hit target so we can review + fix instead of waiting it out.
            if args.min_accuracy and tally["done"] >= args.warmup:
                running = tally["correct"] / tally["done"]
                if running < args.min_accuracy and "accuracy" not in aborted:
                    aborted.add("accuracy")
                    print(
                        f"\n!! Accuracy breaker: {running:.1%} < {args.min_accuracy:.0%} "
                        f"after {tally['done']} questions — aborting for review.\n",
                        flush=True,
                    )
            return outcome

    with cache.install():
        outcomes = await asyncio.gather(*(_bounded(i, item) for i, item in enumerate(sample)))
    print(f"\nCache: {cache.hits} answers reused, {cache.misses} paid for")
    _print_scores(
        [outcome for outcome in outcomes if outcome is not None], sample, meter, aborted, args
    )


if __name__ == "__main__":
    asyncio.run(main())
