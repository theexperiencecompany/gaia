"""Transcript -> structured memories: the write-path LLM calls.

Two operations, both built on the default model with structured output. A failed
extraction raises, so the caller retries the transcript instead of recording it as
learned; a failed reconcile degrades to all-NEW decisions, which loses nothing.
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import TypeVar

from langchain_core.exceptions import OutputParserException
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel, Field, ValidationError

from app.agents.llm.client import (
    StructuredCallOptions,
    ainvoke_structured_gemini,
    silent_metered_config,
)
from app.agents.llm.exceptions import LLM_FALLBACK_EXCEPTIONS, LLMNotConfiguredError
from app.constants.llm import ReasoningLevel
from app.constants.memory import (
    EXTRACTION_TRANSCRIPT_HEAD_CHARS,
    EXTRACTION_TRANSCRIPT_MAX_CHARS,
    EXTRACTION_TRANSCRIPT_TAIL_CHARS,
    ReconcileOutcome,
)
from app.memory.prompts import (
    CATEGORIZE_SYSTEM_PROMPT,
    DOCUMENT_VERIFICATION_PROMPT,
    EPISODE_SUMMARY_SYSTEM_PROMPT,
    EXTRACTION_FOLDER_TREE_BLOCK,
    EXTRACTION_SYSTEM_PROMPT,
    FORGET_PROMPT,
    PATTERN_CHECK_PROMPT,
    PATTERN_SYSTEM_PROMPT,
    RECONCILE_SYSTEM_PROMPT,
)
from app.memory.schemas import (
    ConsolidatedDocument,
    EpisodeSummary,
    ExtractedFact,
    ExtractedMemoryBatch,
    FactCategorization,
    LearnedPattern,
    LearnedPatterns,
    PatternChecks,
    ReconcileBatchResult,
    ReconcileDecision,
    RevealingRecords,
    VerifiedDocument,
)
from app.models.message_models import CHAT_TURNS
from shared.py.wide_events import log

_StructuredT = TypeVar("_StructuredT", bound=BaseModel)

_TRANSCRIPT_TRUNCATION_MARKER = "\n[... transcript truncated ...]\n"


# Without ``silent`` these tokens get captured by the chat token stream and
# rendered as assistant text. ``configurable.user_id`` meters this background
# spend against the right budget.
def _silent_config(user_id: str) -> RunnableConfig:
    config: RunnableConfig = {
        **silent_metered_config(user_id),
        "tags": ["memory_internal"],
    }
    # Sticky-routing chain per user (not per conversation), so extractions
    # keep landing on the upstream holding this user's transcript prefixes.
    # Indexing, not .get: a missing configurable should fail loud.
    config["configurable"] = {
        **config["configurable"],
        "session_id": f"memory-{user_id}",
    }
    return config


# Provider failures and malformed structured output both degrade to None so
# the memory helper never breaks the chat that spawned it.
_STRUCTURED_FAILURE_EXCEPTIONS: tuple[type[BaseException], ...] = (
    *LLM_FALLBACK_EXCEPTIONS,
    ValidationError,
    OutputParserException,
)


class MemoryExtractionError(RuntimeError):
    """No provider could extract memories, so the transcript has not been learned from."""


class SimilarMemory(BaseModel):
    """An existing memory candidate handed to the reconcile LLM."""

    id: str = Field(description="Memory ID in the canonical store")
    content: str = Field(description="The stored fact content")
    age_days: int = Field(description="How many days ago this memory was stored")
    happened_on: date | None = Field(
        default=None, description="The day, for something that happened"
    )


def format_transcript(messages: list[dict[str, str]]) -> str:
    """Render conversation messages as a plain-text transcript for the LLM.

    Capped at EXTRACTION_TRANSCRIPT_MAX_CHARS using a head+tail strategy:
    the opening context and the most recent exchanges matter most, the middle
    is dropped.
    """
    lines = [
        f"{turn.role}: {turn.content}"
        for turn in CHAT_TURNS.validate_python(messages)
        if turn.content
    ]
    transcript = "\n".join(lines)
    if len(transcript) <= EXTRACTION_TRANSCRIPT_MAX_CHARS:
        return transcript
    head = transcript[:EXTRACTION_TRANSCRIPT_HEAD_CHARS]
    tail = transcript[-EXTRACTION_TRANSCRIPT_TAIL_CHARS:]
    return f"{head}{_TRANSCRIPT_TRUNCATION_MARKER}{tail}"


async def _invoke_structured(
    output_model: type[_StructuredT],
    messages: list[BaseMessage],
    *,
    operation: str,
    user_id: str,
    reasoning: ReasoningLevel | None = None,
) -> _StructuredT | None:
    """Structured-output call on the memory lane via ainvoke_structured_gemini.

    Prefers direct Gemini (see that function) since concurrent requests on
    the same provider's cache store wipe each other's cached chains mid-read
    (measured); falls back to the aux lane, losing cache isolation, not the
    memory. Returns None only when every provider failed.
    """
    try:
        if reasoning is not None:
            return await ainvoke_structured_gemini(
                output_model,
                messages,
                label=f"memory:{operation}",
                config=_silent_config(user_id),
                options=StructuredCallOptions(reasoning=reasoning),
            )
        return await ainvoke_structured_gemini(
            output_model, messages, label=f"memory:{operation}", config=_silent_config(user_id)
        )
    except LLMNotConfiguredError as e:
        log.error(
            "memory_llm_no_provider", operation=operation, error_type=type(e).__name__, error=str(e)
        )
        return None
    except _STRUCTURED_FAILURE_EXCEPTIONS as e:
        log.error(
            "memory_llm_failed", operation=operation, error_type=type(e).__name__, error=str(e)
        )
        return None


@dataclass(frozen=True)
class ExtractionContext:
    """What the extractor knows about the user and their memory besides the transcript."""

    user_name: str
    folder_tree: str
    recent_facts: list[str]
    current_date: datetime
    journaled_today: list[str] | None = None
    open_agenda: list[str] | None = None
    extraction_hints: str | None = None


async def extract_memories(
    messages: list[dict[str, str]], *, user_id: str, context: ExtractionContext
) -> ExtractedMemoryBatch:
    """Extract durable facts, episode entries and agenda updates from a conversation.

    Raises MemoryExtractionError when every provider failed: an empty batch would read
    as "nothing to remember" and the conversation would never be extracted again.
    """
    transcript = format_transcript(messages)
    if not transcript:
        return ExtractedMemoryBatch()

    hints_section = f"\n{context.extraction_hints}\n" if context.extraction_hints else ""
    recent_facts_section = (
        "\n".join(f"- {fact}" for fact in context.recent_facts)
        if context.recent_facts
        else "(none yet)"
    )
    journal_section = (
        "\n".join(f"- {line}" for line in context.journaled_today)
        if context.journaled_today
        else "(empty)"
    )
    agenda_section = (
        "\n".join(f"- {item}" for item in context.open_agenda)
        if context.open_agenda
        else "(nothing open)"
    )
    # The system prompt is deliberately user-agnostic (formatting the name in
    # meant no user's traffic could warm another's: measured 87% zero cache
    # hits). The name rides the volatile tail instead.
    system_prompt = EXTRACTION_SYSTEM_PROMPT
    # Volatile context rides in a TRAILING message so the byte-prefix cache
    # doesn't break; within it, order is by churn rate slowest-first, so one
    # new fact doesn't re-send the whole journal on every extraction.
    subject_name = context.user_name.strip()
    if not subject_name or subject_name.lower() in {"the user", "user"}:
        subject_line = 'No personal name is set for `user:`; write every fact in third person using "The user" as the subject.\n'
    else:
        subject_line = (
            f"The user in this transcript (`user:`) is {subject_name}. "
            "Write every fact using this real name.\n"
        )
    volatile_context = (
        subject_line + f"Today is {context.current_date:%A, %d %B %Y}.\n"
        f"## The user's open agenda\n{agenda_section}\n"
        "## Today's journal so far (do NOT repeat these events, even reworded)\n"
        f"{journal_section}\n"
        + EXTRACTION_FOLDER_TREE_BLOCK.format(folder_tree=context.folder_tree or "(no folders yet)")
        + f"\n## Recently stored facts (do NOT re-extract these)\n{recent_facts_section}"
        + hints_section
    )

    result = await _invoke_structured(
        ExtractedMemoryBatch,
        [
            SystemMessage(content=system_prompt),
            HumanMessage(content=transcript),
            HumanMessage(content=volatile_context),
        ],
        operation="extraction",
        user_id=user_id,
    )
    if result is None:
        raise MemoryExtractionError("every provider failed to extract memories")

    return result


async def categorize_fact(
    content: str,
    *,
    user_id: str,
    folder_tree: str,
    current_date: datetime,
) -> FactCategorization | None:
    """File a single manually added fact: folder, kind, importance, entities.

    Used by the add_memory path, which skips transcript extraction. Returns
    None on total LLM failure — callers fall back to defaults.
    """
    system_prompt = CATEGORIZE_SYSTEM_PROMPT.format(
        current_date=f"{current_date:%A, %d %B %Y}",
        folder_tree=folder_tree or "(no folders yet)",
    )
    return await _invoke_structured(
        FactCategorization,
        [SystemMessage(content=system_prompt), HumanMessage(content=content)],
        operation="categorize",
        user_id=user_id,
    )


async def summarize_episode_entries(entries: list[str], *, user_id: str) -> str | None:
    """Summarize one day's journal entries (day-rollover, one LLM call).

    Returns None on total LLM failure — the day simply stays unsummarized
    and is retried on the next rollover check.
    """
    if not entries:
        return None
    result = await _invoke_structured(
        EpisodeSummary,
        [
            SystemMessage(content=EPISODE_SUMMARY_SYSTEM_PROMPT),
            HumanMessage(content="\n".join(entries)),
        ],
        operation="episode_summary",
        user_id=user_id,
    )
    return result.summary if result else None


async def rewrite_core_document(system_prompt: str, inputs: str, *, user_id: str) -> str | None:
    """Rewrite one core memory document from its inputs (consolidation pass).

    Returns None on total LLM failure — the document simply keeps its
    previous version until the next consolidation.
    """
    result = await _invoke_structured(
        ConsolidatedDocument,
        [SystemMessage(content=system_prompt), HumanMessage(content=inputs)],
        operation="consolidate",
        user_id=user_id,
        reasoning=ReasoningLevel.LIGHT,
    )
    return result.content if result else None


async def verify_core_document(
    content: str, facts: list[str], *, user_id: str
) -> VerifiedDocument | None:
    """Strike document lines the source facts do not support (consolidation pass).

    Returns None on total LLM failure — the caller keeps the unverified
    document rather than losing the rewrite.
    """
    fact_lines = "\n".join(f"- {fact}" for fact in facts)
    return await _invoke_structured(
        VerifiedDocument,
        [
            SystemMessage(content=DOCUMENT_VERIFICATION_PROMPT),
            HumanMessage(content=f"## Document\n{content}\n\n## Source facts\n{fact_lines}"),
        ],
        operation="verify_document",
        user_id=user_id,
        reasoning=ReasoningLevel.LIGHT,
    )


async def pick_revealing(subject: str, records: list[str], *, user_id: str) -> list[int] | None:
    """Return the numbers, from 1, of the records that give the subject away; None when the model failed."""
    numbered = "\n".join(f"{number}. {record}" for number, record in enumerate(records, 1))
    result = await _invoke_structured(
        RevealingRecords,
        [
            SystemMessage(content=FORGET_PROMPT),
            HumanMessage(content=f"## To forget\n{subject}\n\n## Records\n{numbered}"),
        ],
        operation="forget",
        user_id=user_id,
    )
    return result.numbers if result else None


async def propose_patterns(
    memories: list[str], *, user_id: str, user_name: str
) -> list[LearnedPattern]:
    """Ask what the numbered memories show the user keeps doing; empty when the model failed."""
    numbered = "\n".join(f"{number}. {memory}" for number, memory in enumerate(memories, 1))
    result = await _invoke_structured(
        LearnedPatterns,
        [
            SystemMessage(content=PATTERN_SYSTEM_PROMPT),
            HumanMessage(content=f"The user is {user_name}.\n\n{numbered}"),
        ],
        operation="patterns",
        user_id=user_id,
    )
    return result.patterns if result else []


async def check_patterns(patterns: list[tuple[str, list[str]]], *, user_id: str) -> list[bool]:
    """Judge each (statement, examples) apart from the call that proposed it; False unless it passes.

    The proposer was told to leave out private things and still wrote "experiences low mood
    on Fridays": asked one narrow question about one sentence, the same model does not.
    """
    result = await _invoke_structured(
        PatternChecks,
        [
            SystemMessage(content=PATTERN_CHECK_PROMPT),
            HumanMessage(
                content="\n\n".join(
                    f"PATTERN {number}: {statement}\n"
                    + "\n".join(f"- {example}" for example in examples)
                    for number, (statement, examples) in enumerate(patterns, 1)
                )
            ),
        ],
        operation="pattern_check",
        user_id=user_id,
    )
    if result is None or len(result.checks) != len(patterns):
        return [False] * len(patterns)
    return [check.same_thing and check.useful and not check.private for check in result.checks]


def _happened(day: date | None) -> str:
    return f" (happened {day})" if day else ""


def _format_reconcile_input(pairs: list[tuple[ExtractedFact, list[SimilarMemory]]]) -> str:
    """Render (new fact, similar existing memories) pairs for the reconcile LLM."""
    blocks: list[str] = []
    for index, (fact, candidates) in enumerate(pairs):
        lines = [f"NEW FACT {index}{_happened(fact.happened_on)}: {fact.content}"]
        if candidates:
            lines.append("SIMILAR EXISTING MEMORIES:")
            lines.extend(
                f"- id={candidate.id} (age {candidate.age_days}d){_happened(candidate.happened_on)}: {candidate.content}"
                for candidate in candidates
            )
        else:
            lines.append("SIMILAR EXISTING MEMORIES: (none)")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _all_new_decisions(count: int) -> ReconcileBatchResult:
    """Fallback result: treat every fact as NEW (safe — nothing is lost or merged)."""
    return ReconcileBatchResult(
        decisions=[
            ReconcileDecision(new_fact_index=index, decision=ReconcileOutcome.NEW)
            for index in range(count)
        ]
    )


async def reconcile_facts(
    pairs: list[tuple[ExtractedFact, list[SimilarMemory]]],
    *,
    user_id: str,
) -> ReconcileBatchResult:
    """Decide how each new fact relates to its similar existing memories.

    One batched LLM call for all facts. On total failure every fact is
    treated as NEW — never raises into callers.
    """
    if not pairs:
        return ReconcileBatchResult()

    result = await _invoke_structured(
        ReconcileBatchResult,
        [
            SystemMessage(content=RECONCILE_SYSTEM_PROMPT),
            HumanMessage(content=_format_reconcile_input(pairs)),
        ],
        operation="reconcile",
        user_id=user_id,
        reasoning=ReasoningLevel.LIGHT,
    )
    if result is None:
        log.error(
            "memory_reconcile_failed",
            error_type="llm_returned_none",
            fact_count=len(pairs),
            fallback="all_new",
        )
        return _all_new_decisions(len(pairs))

    # Normalize: one decision per fact, indexed 0..n-1; anything the LLM
    # missed or pointed out of range defaults to NEW.
    by_index = {
        decision.new_fact_index: decision
        for decision in result.decisions
        if 0 <= decision.new_fact_index < len(pairs)
    }
    decisions = [
        by_index.get(index, ReconcileDecision(new_fact_index=index, decision=ReconcileOutcome.NEW))
        for index in range(len(pairs))
    ]
    return ReconcileBatchResult(decisions=decisions)
