"""Tool-output compaction middleware.

Bounds how much a single tool observation can contribute to the context.
Once compaction triggers: (1) workspace spill (optional, lossless) writes
RAW output to /workspace/sessions/{conv}/tool_outputs/, leaving a pointer
to mine with query_json/grep — skipped on JuiceFS-less deployments (issue
#916); (2) with summary_llm, one bounded call digests the output; without
one, a deterministic preview or head+tail truncation as last resort.

Truncation exists because unchanged output removed the only bound on
context growth (a native run once hit 131k median input tokens and the
step limit). Triggers: per-tool (exceeds max_output_chars) or thread-level
(exceeds compaction_threshold, compacting anything over MIN_COMPACTION_SIZE).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import json
from typing import Literal, TypedDict, cast, override

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.language_models import LanguageModelLike
from langchain_core.messages import (
    AnyMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.runnables import ensure_config
from langchain_core.runnables.config import merge_configs
from langgraph.types import Command

from app.agents.llm.client import SILENT_LLM_CONFIG, LLMInvokeOptions, ainvoke_llm
from app.agents.llm.lane import run_input_window
from app.agents.llm.multimodal import (
    MessageContent,
    approx_content_chars,
    extract_text_content,
    has_media_blocks,
)
from app.agents.tools.execute.response_shaper import (
    SlimResult,
    slim_records_for_preview,
    slim_structured_payload,
)
from app.agents.tools.execute.unwrap import unwrap_execute_call
from app.agents.workspace.offload import (
    OffloadInfo,
    extract_offload_records,
    locate_record_list,
    mark_offload,
    read_offload,
    sniff_offload_fmt,
    tools_for_offload,
)
from app.constants.llm import (
    DEFAULT_MAX_TOKENS,
    OPENAI_REASONING_EFFORT,
    REASONING_FIELD_ID,
    ReasoningLevel,
)
from app.constants.llm_ledger import DIGEST_LABEL
from app.constants.log_tags import LogTag
from app.constants.offload import (
    OFFLOAD_BULK_SCRIPT_INSTRUCTION,
    RECORD_FIELD_BUDGET_CHARS,
    RECORD_FIELD_SAMPLE_RECORDS,
)
from app.constants.summarization import (
    COMPACTION_FALLBACK_HEAD_CHARS,
    COMPACTION_FALLBACK_TAIL_CHARS,
    COMPACTION_INLINE_HEAD_CHARS,
    COMPACTION_SUMMARY_INPUT_HEAD_CHARS,
    COMPACTION_SUMMARY_INPUT_TAIL_CHARS,
    COMPACTION_SUMMARY_MAX_CHARS,
    COMPACTION_SUMMARY_TIMEOUT_SECONDS,
    MIN_COMPACTION_SIZE,
)
from app.models.agent_models import AgentConfigurable, runtime_configurable
from app.services.hil.utils import raw_tool_call
from app.services.storage import JuiceFSUnavailable, write_session_file
from shared.py.wide_events import log

# The file-format discriminator carried by every offload marker.
OffloadFmt = Literal["json", "jsonl", "text"]

COMPACTION_TRUNCATED_MARKER = "[Compacted in context]"


class _ToolBindingState(TypedDict, total=False):
    """The graph-state channels a tool request's state and a tool's Command update carry here."""

    messages: list[AnyMessage]
    selected_tool_ids: list[str]


@dataclass(frozen=True)
class ToolOutput:
    """One tool result as the compaction path receives it."""

    content: MessageContent
    tool_name: str
    tool_call_id: str
    status: str = "success"
    existing_additional_kwargs: dict[str, object] | None = None


@dataclass(frozen=True)
class Workspace:
    """Where a spill lands; both ids are needed to write one."""

    user_id: str | None
    conversation_id: str | None


@dataclass(frozen=True)
class CompactionPolicy:
    """The limits one tool's output is judged against."""

    max_output_chars: int
    compaction_threshold: float
    always_persist: bool = False
    excluded: bool = False
    max_records: int | None = None
    # When > 0 and workspace spill succeeded, outputs <= this many chars get a
    # deterministic inline preview instead of an extra LLM summarization call.
    llm_digest_min_chars: int = 0


@dataclass(frozen=True)
class ToolRules:
    """Per-tool overrides of the size rule."""

    always_persist: list[str] | None = None
    excluded: set[str] | None = None
    # Spill once the output carries more records than this, whatever its size.
    max_records: Mapping[str, int] | None = None


@dataclass(frozen=True)
class _CompactionTarget:
    """An output already judged too big, with what its replacement message must carry."""

    content_str: str
    tool_name: str
    tool_call_id: str
    reason: str
    status: str
    existing_additional_kwargs: dict[str, object]


def estimate_context_usage(messages: Sequence[AnyMessage], context_window: int) -> float:
    """Estimate the fraction of the context window consumed by messages.

    Uses the same 4-chars-per-token heuristic as the rest of the agent stack.
    """
    if not messages:
        return 0.0
    total_chars = sum(approx_content_chars(getattr(m, "content", "")) for m in messages)
    estimated_tokens = total_chars // 4
    return min(estimated_tokens / context_window, 1.0)


def should_compact_output(
    content_str: str, context_usage: float, policy: CompactionPolicy
) -> tuple[bool, str]:
    """Decide whether a tool output should be spilled to the workspace.

    Returns (should_compact, reason); reason is empty when not compacting.
    """
    if policy.excluded:
        return False, ""
    size = len(content_str)
    if policy.always_persist:
        return True, "always_persist_tool"
    if policy.max_records is not None:
        extracted = extract_offload_records(content_str)
        if extracted is not None and len(extracted.records) > policy.max_records:
            return True, f"record_limit ({len(extracted.records)} records)"
    if size < MIN_COMPACTION_SIZE:
        return False, ""
    if size > policy.max_output_chars:
        return True, f"large_output ({size} chars)"
    if context_usage >= policy.compaction_threshold:
        return True, f"context_threshold ({context_usage:.1%} used)"
    return False, ""


def _summarize_output(content: str, tool_name: str) -> str:
    extracted = extract_offload_records(content)
    if extracted is not None:
        # The spilled file holds only the records, so the fields around them stay here.
        return (
            f"[{tool_name}] Returned {len(extracted.records)} records "
            f"(alongside {json.dumps(extracted.metadata)}). "
            f"Preview: {json.dumps(extracted.records[:3])[:200]}..."
        )
    try:
        data = json.loads(content)
        if isinstance(data, list):
            preview = data[:3] if len(data) > 3 else data
            return (
                f"[{tool_name}] Returned {len(data)} items. "
                f"Preview: {json.dumps(preview, default=str)[:200]}..."
            )
        if isinstance(data, dict):
            keys = list(data.keys())[:5]
            return f"[{tool_name}] Returned object with keys: {keys}..."
    except (json.JSONDecodeError, TypeError):
        pass
    if len(content) > 500:
        return f"[{tool_name}] {content[:500]}..."
    return f"[{tool_name}] {content}"


_COMPACTION_SUMMARIZER_SYSTEM_PROMPT = """You compress tool outputs for an AI agent's context. Write a dense, factual digest of the tool output below.

Rules:
- Preserve exactly: record/result counts, IDs, names, dates, statuses, totals, and any errors or warnings (keep errors near-verbatim).
- For long repetitive collections: state the count and item shape, then quote 2-3 representative items.
- Keep anything that directly answers what the tool was apparently asked; drop boilerplate, pagination filler, and repetition.
- Plain text only. No preamble (never start with "Here is" or similar), no commentary about yourself. At most {max_chars} characters."""


def _summary_input_sample(content_str: str) -> str:
    """Head+tail sample of the output sized for the summarizer prompt.

    Mirrors the truncation fallback's rationale: schema/first records live at the
    front, totals/errors at the end, and the middle of a huge listing carries the
    least information per char.
    """
    if (
        len(content_str)
        <= COMPACTION_SUMMARY_INPUT_HEAD_CHARS + COMPACTION_SUMMARY_INPUT_TAIL_CHARS
    ):
        return content_str
    dropped = (
        len(content_str) - COMPACTION_SUMMARY_INPUT_HEAD_CHARS - COMPACTION_SUMMARY_INPUT_TAIL_CHARS
    )
    return (
        f"{content_str[:COMPACTION_SUMMARY_INPUT_HEAD_CHARS]}\n"
        f"[... {dropped} middle chars omitted from this sample ...]\n"
        f"{content_str[-COMPACTION_SUMMARY_INPUT_TAIL_CHARS:]}"
    )


async def _llm_summarize_output(
    summary_llm: LanguageModelLike, content_str: str, tool_name: str
) -> str | None:
    """Digest an oversized tool output into a bounded in-context summary.

    Single attempt under a hard timeout — the compaction path runs inside the
    tool loop, so a slow endpoint must never stall it. Returns None on any
    failure (or an empty/unusable response); callers degrade to the deterministic
    tiers, and the failure is logged loudly rather than swallowed.
    """
    prompt = f"Tool: {tool_name}\n\nOutput to digest:\n{_summary_input_sample(content_str)}"
    try:
        response = await ainvoke_llm(
            summary_llm,
            [
                SystemMessage(
                    content=_COMPACTION_SUMMARIZER_SYSTEM_PROMPT.format(
                        max_chars=COMPACTION_SUMMARY_MAX_CHARS
                    )
                ),
                HumanMessage(content=prompt),
            ],
            # The run's own config names who the call is for. Silent, or its tokens would
            # stream as reply text: it runs inside the tool node.
            config=merge_configs(
                ensure_config(),
                SILENT_LLM_CONFIG,
                {
                    "configurable": {
                        REASONING_FIELD_ID: {"effort": OPENAI_REASONING_EFFORT[ReasoningLevel.OFF]}
                    }
                },
            ),
            label=DIGEST_LABEL,
            options=LLMInvokeOptions(max_attempts=1, timeout=COMPACTION_SUMMARY_TIMEOUT_SECONDS),
        )
    except Exception as e:
        log.warning(
            f"{LogTag.AGENT} LLM compaction summary failed; falling back to deterministic tiers",
            tool_name=tool_name,
            error_type=type(e).__name__,
            error=str(e),
        )
        return None
    response_message = getattr(response, "content", "")
    if not isinstance(response_message, (str, list)):
        log.warning(
            f"{LogTag.AGENT} LLM compaction summary returned an unusable payload",
            tool_name=tool_name,
            payload_type=type(response_message).__name__,
        )
        return None
    text = extract_text_content(response_message).strip()
    if not text:
        log.warning(
            f"{LogTag.AGENT} LLM compaction summary was empty; falling back to deterministic tiers",
            tool_name=tool_name,
        )
        return None
    # Hard cap regardless of what the model returned — the whole point of the
    # tier is a bounded payload, and a rambling digest would undo the offload.
    if len(text) > COMPACTION_SUMMARY_MAX_CHARS:
        text = text[:COMPACTION_SUMMARY_MAX_CHARS].rstrip() + "…[digest truncated]"
    return text


async def _write_raw_output(
    *, content_str: str, tool_name: str, user_id: str, conversation_id: str
) -> tuple[OffloadFmt, str]:
    """Write the RAW output to the workspace; return (fmt, sandbox_path).

    The raw content (not a metadata wrapper) is written so query_json/grep can
    mine it directly; an enveloped record list (a Composio {"data": ...} result)
    is written as its records, one JSONL line each, so query_json filters the
    records rather than the envelope. Raises on any storage failure.
    """
    extracted = extract_offload_records(content_str)
    fmt: OffloadFmt
    if extracted is not None:
        fmt = "jsonl"
        file_content = "\n".join(json.dumps(record) for record in extracted.records)
    else:
        fmt = sniff_offload_fmt(content_str)
        file_content = content_str
    ext = {"json": "json", "jsonl": "jsonl", "text": "txt"}[fmt]
    content_hash = hashlib.md5(content_str.encode(), usedforsecurity=False).hexdigest()[:8]  # nosec B324
    timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    relative_path = f"tool_outputs/{tool_name}_{timestamp}_{content_hash}.{ext}"

    _, sandbox_path = await write_session_file(
        user_id=user_id,
        conversation_id=conversation_id,
        relative_path=relative_path,
        content=file_content,
    )
    return fmt, sandbox_path


def _offload_kwargs(
    *, sandbox_path: str, fmt: OffloadFmt, content_str: str, tool_name: str
) -> OffloadInfo:
    return {
        "path": sandbox_path,
        "bytes": len(content_str.encode("utf-8")),
        "fmt": fmt,
        "producer": tool_name,
        "records": None,
    }


def _record_fields(content_str: str) -> str:
    """Field names from the first offloaded records (first-seen order, char-budgeted)."""
    records: list[dict[str, object]] = []  # pragma: no mutate
    try:
        payload = json.loads(content_str)
    except (RecursionError, ValueError):
        payload = None  # pragma: no mutate
    if isinstance(payload, list):
        records = [item for item in payload if isinstance(item, dict)]
    else:
        extracted = extract_offload_records(content_str)
        records = extracted.records if extracted is not None else []
    names: list[str] = []
    seen: set[str] = set()
    budget = RECORD_FIELD_BUDGET_CHARS
    for record in records[:RECORD_FIELD_SAMPLE_RECORDS]:
        for key in record:
            if key in seen:
                continue
            cost = len(key) + 2
            if cost > budget:
                continue
            seen.add(key)
            names.append(key)
            budget -= cost
    return ", ".join(names)


def _stub_spill_message(
    output: _CompactionTarget, *, fmt: OffloadFmt, sandbox_path: str
) -> ToolMessage:
    """Build the deterministic-preview spill message for an already-written file.

    The degraded payload shape used when no LLM summarizer produced a digest:
    heuristic preview plus the file pointer. _write_raw_output wrote the
    file; this only renders the in-context replacement.
    """
    summary = _summarize_output(output.content_str, output.tool_name)
    size_kb = len(output.content_str) / 1024
    mine = (
        "prefer `query_json` (structured records) or `grep` (text)"
        if fmt in ("json", "jsonl")
        else "use `grep` to pull matching lines"
    )
    bulk_mining = (
        "`query_json` (filter/group_count_by/count_only) or `grep`"
        if fmt in ("json", "jsonl")
        else "`grep`"
    )
    fields = _record_fields(output.content_str)
    fields_line = f"[Record fields: {fields}]\n" if fields else ""
    body = (
        f"{summary}\n\n"
        f"[Full output ({size_kb:.1f} KB / {len(output.content_str)} chars) "
        f"stored at: {sandbox_path}]\n"
        f"{fields_line}"
        f"[Mine only the matching slice into context with the tools below; "
        f"{OFFLOAD_BULK_SCRIPT_INSTRUCTION.format(path=sandbox_path, mining=bulk_mining)}. "
        f"For a single lookup, {mine}.]"
    )

    offload: OffloadInfo = _offload_kwargs(
        sandbox_path=sandbox_path,
        fmt=fmt,
        content_str=output.content_str,
        tool_name=output.tool_name,
    )

    log.info(
        f"{LogTag.AGENT} Compacted tool output",
        tool_name=output.tool_name,
        content_chars=len(output.content_str),
        sandbox_path=sandbox_path,
        reason=output.reason,
    )
    return ToolMessage(
        content=body,
        tool_call_id=output.tool_call_id,
        name=output.tool_name,
        # Preserve the source status so an error result stays an error after
        # compaction — otherwise downstream `status == "error"` checks (loop
        # guard, error handling) would treat the spilled output as a success.
        status=output.status,
        additional_kwargs=mark_offload(
            {
                **output.existing_additional_kwargs,
                "workspace_path": sandbox_path,
                "original_length": len(output.content_str),
                "compacted": True,
                "compaction_reason": output.reason,
                "compaction_strategy": "workspace_spill",
            },
            offload,
        ),
    )


def _inline_preview_unspilled_message(output: _CompactionTarget) -> ToolMessage:
    """Return a bounded inline preview when workspace spill is unavailable."""
    if _is_structured_json_payload(output.content_str):
        preview = _inline_preview_body(output.content_str, COMPACTION_INLINE_HEAD_CHARS)
        body = (
            f"[{output.tool_name} preview: {output.reason}; "
            f"{len(output.content_str)} chars total]\n{preview}"
        )
    else:
        tail_chars = min(2_000, COMPACTION_INLINE_HEAD_CHARS // 4)
        head_chars = COMPACTION_INLINE_HEAD_CHARS - tail_chars
        if len(output.content_str) <= head_chars + tail_chars:
            body = (
                f"[{output.tool_name} preview: {output.reason}; "
                f"{len(output.content_str)} chars total]\n{output.content_str}"
            )
        else:
            head = output.content_str[:head_chars]
            tail = output.content_str[-tail_chars:]
            omitted = len(output.content_str) - head_chars - tail_chars
            body = (
                f"[{output.tool_name} preview: {output.reason}; "
                f"{len(output.content_str)} chars total, {omitted} middle chars omitted]\n"
                f"{head}\n\n... [{omitted} chars omitted] ...\n\n{tail}"
            )
    log.info(
        f"{LogTag.AGENT} Compacted tool output with unspilled inline preview",
        tool_name=output.tool_name,
        content_chars=len(output.content_str),
        reason=output.reason,
    )
    return ToolMessage(
        content=body,
        tool_call_id=output.tool_call_id,
        name=output.tool_name,
        status=output.status,
        additional_kwargs={
            **output.existing_additional_kwargs,
            "original_length": len(output.content_str),
            "compacted": True,
            "compaction_reason": output.reason,
            "compaction_strategy": "inline_preview_truncated",
        },
    )


def _slimmed_inline_message(
    output: _CompactionTarget,
    *,
    slimmed: SlimResult,
    spilled: tuple[OffloadFmt, str] | None,
) -> ToolMessage:
    """Return all structurally slimmed records inline, with an optional raw spill pointer."""
    note = (
        "plumbing dropped & long prose excerpted"
        if slimmed.prose_excerpted
        else "plumbing/null fields dropped"
    )
    body = slimmed.rendered
    additional: dict[str, object] = {
        **output.existing_additional_kwargs,
        "original_length": len(output.content_str),
        "compacted": True,
        "compaction_reason": output.reason,
        "compaction_strategy": "slimmed_inline",
        "prose_excerpted": slimmed.prose_excerpted,
    }
    if spilled is not None:
        fmt, sandbox_path = spilled
        size_kb = len(output.content_str) / 1024
        body = (
            f"{body}\n\n"
            f"[{output.tool_name}: all {slimmed.record_count} records inline ({note}; "
            f"{size_kb:.1f} KB raw -> {slimmed.slimmed_chars / 1024:.1f} KB). "
            f"Full raw output saved at: {sandbox_path} — use query_json/grep for untouched fields.]"
        )
        additional["workspace_path"] = sandbox_path
        additional["compaction_strategy"] = "slimmed_inline_workspace_spill"
        additional = mark_offload(
            additional,
            _offload_kwargs(
                sandbox_path=sandbox_path,
                fmt=fmt,
                content_str=output.content_str,
                tool_name=output.tool_name,
            ),
        )
    log.info(
        f"{LogTag.AGENT} Structurally slimmed tool output inline",
        tool_name=output.tool_name,
        raw_chars=slimmed.raw_chars,
        slimmed_chars=slimmed.slimmed_chars,
        record_count=slimmed.record_count,
        prose_excerpted=slimmed.prose_excerpted,
        workspace_spill=bool(spilled),
    )
    return ToolMessage(
        content=body,
        tool_call_id=output.tool_call_id,
        name=output.tool_name,
        status=output.status,
        additional_kwargs=additional,
    )


def _summarized_compact_message(
    output: _CompactionTarget, *, summary: str, spilled: tuple[OffloadFmt, str] | None
) -> ToolMessage:
    """Build the LLM-summary compaction message, with an optional spill pointer.

    The digest IS the payload. When the raw output was also spilled, a
    one-line pointer rides along for lossless recovery; otherwise the
    summary stands alone. spilled is (fmt, sandbox_path) from _write_raw_output.
    """
    body = f"[{output.tool_name} compacted: {output.reason}] {summary}"
    extracted = extract_offload_records(output.content_str)
    if extracted is not None and extracted.metadata:
        # The spilled file holds only the records, and the digest may drop these fields.
        body += f"\n\n[Envelope fields: {json.dumps(extracted.metadata)}]"
    additional: dict[str, object] = {
        **output.existing_additional_kwargs,
        "original_length": len(output.content_str),
        "compacted": True,
        "compaction_reason": output.reason,
        "compaction_strategy": "llm_summary",
    }
    if spilled:
        fmt, sandbox_path = spilled
        mine = "query_json/grep" if fmt in ("json", "jsonl") else "grep"
        bulk_mining = (
            "`query_json` (filter/group_count_by/count_only) or `grep`"
            if fmt in ("json", "jsonl")
            else "`grep`"
        )
        size_kb = len(output.content_str) / 1024
        fields = _record_fields(output.content_str)
        fields_part = f" Record fields: {fields}." if fields else ""
        body += (
            f"\n\n[Full raw output ({size_kb:.1f} KB) saved at {sandbox_path}.{fields_part} If the "
            f"digest missed something you need: "
            f"{OFFLOAD_BULK_SCRIPT_INSTRUCTION.format(path=sandbox_path, mining=bulk_mining)}. "
            f"For a single lookup, mine just that with {mine}; the full output "
            f"stays on disk.]"
        )
        additional["workspace_path"] = sandbox_path
        additional["compaction_strategy"] = "llm_summary_workspace_spill"

    log.info(
        f"{LogTag.AGENT} Compacted tool output into an LLM summary",
        tool_name=output.tool_name,
        content_chars=len(output.content_str),
        summary_chars=len(summary),
        workspace_spill=bool(spilled),
        reason=output.reason,
    )
    return ToolMessage(
        content=body,
        tool_call_id=output.tool_call_id,
        name=output.tool_name,
        # Preserve the source status so an error result stays an error after
        # compaction — same contract as the other tiers.
        status=output.status,
        additional_kwargs=(
            mark_offload(
                additional,
                _offload_kwargs(
                    sandbox_path=spilled[1],
                    fmt=spilled[0],
                    content_str=output.content_str,
                    tool_name=output.tool_name,
                ),
            )
            if spilled
            else additional
        ),
    )


def _truncate_in_context(output: _CompactionTarget) -> ToolMessage | None:
    """Compact the output in place, keeping its head and tail plus a loud marker.

    The fallback tier, used when no workspace file can be written. Unlike a
    spill this is LOSSY and unrecoverable, so the marker says so explicitly.
    Returns None when the output already fits the budget.
    """
    kept = COMPACTION_FALLBACK_HEAD_CHARS + COMPACTION_FALLBACK_TAIL_CHARS
    dropped = len(output.content_str) - kept
    if dropped <= 0:
        return None

    body = (
        f"{COMPACTION_TRUNCATED_MARKER} {output.tool_name} returned {len(output.content_str)} chars "
        f"({output.reason}). The full output could NOT be saved for later and the middle "
        f"{dropped} chars are gone for good. The first "
        f"{COMPACTION_FALLBACK_HEAD_CHARS} and last {COMPACTION_FALLBACK_TAIL_CHARS} "
        f"chars are below. If you need what was dropped, call the tool again with a "
        f"narrower query rather than assuming this is the complete result.\n\n"
        f"{output.content_str[:COMPACTION_FALLBACK_HEAD_CHARS]}\n\n"
        f"[... {dropped} chars dropped ...]\n\n"
        f"{output.content_str[-COMPACTION_FALLBACK_TAIL_CHARS:]}"
    )

    log.warning(
        f"{LogTag.AGENT} Compacted tool output in context because the workspace was unavailable",
        tool_name=output.tool_name,
        chars_before=len(output.content_str),
        chars_after=len(body),
        dropped=dropped,
        lossy=True,
        reason=output.reason,
    )
    return ToolMessage(
        content=body,
        tool_call_id=output.tool_call_id,
        name=output.tool_name,
        status=output.status,
        additional_kwargs={
            **output.existing_additional_kwargs,
            "original_length": len(output.content_str),
            "compacted": True,
            "compaction_reason": output.reason,
            "compaction_strategy": "in_context_truncation",
            "compaction_lossy": True,
        },
    )


async def _spill_if_possible(
    content_str: str, tool_name: str, workspace: Workspace
) -> tuple[OffloadFmt, str] | None:
    """Write the raw output to the workspace when one exists; None means compact without it."""
    # Missing here is never fatal: every later tier works without a spilled file
    # (issue #916: JuiceFS is an add-on to compaction, not its foundation).
    user_id, conversation_id = workspace.user_id, workspace.conversation_id
    if not user_id or not conversation_id:
        log.warning(
            f"{LogTag.AGENT} Compaction has no workspace identity; compacting without a spill",
            tool_name=tool_name,
            user_id=("set" if user_id else "missing"),
            conversation_id=("set" if conversation_id else "missing"),
        )
        return None
    try:
        return await _write_raw_output(
            content_str=content_str,
            tool_name=tool_name,
            user_id=user_id,
            conversation_id=conversation_id,
        )
    except JuiceFSUnavailable as e:
        log.warning(
            f"{LogTag.AGENT} Workspace unavailable, compacting without a spill",
            tool_name=tool_name,
            error_type=type(e).__name__,
        )
    except Exception as e:
        log.error(
            f"{LogTag.AGENT} Workspace spill failed, compacting without a spill",
            tool_name=tool_name,
            error=str(e),
            error_type=type(e).__name__,
        )
    return None


def _inline_preview_body(content_str: str, budget: int) -> str:
    """Return a deterministic preview of content_str within budget chars.

    For structured record lists (raw JSON array or enveloped records), slims
    plumbing/prose so many records fit cleanly within budget. For prose/dicts,
    keeps an 85/15 head+tail slice so opening context and trailing totals survive.
    """
    located = locate_record_list(content_str, allow_empty=False)
    records: list[object] | None = None
    meta_line = ""
    prose_excerpted = False
    if located is not None:
        slimmed, prose_excerpted = slim_records_for_preview(located.records, budget=budget)
        records = list(slimmed)
        if located.metadata:
            meta_line = f"[Envelope fields: {json.dumps(located.metadata, default=str)[:400]}]\n"
    else:
        try:
            parsed = json.loads(content_str)
            if isinstance(parsed, list):
                records = cast("list[object]", parsed)
        except (json.JSONDecodeError, TypeError, RecursionError):
            records = None

    if records is not None:
        kept: list[str] = []
        used = len(meta_line)
        for item in records:
            line = json.dumps(item, default=str)
            if kept and used + len(line) + 1 > budget:
                break
            if not kept and len(line) > budget:
                kept.append(line[:budget] + "…")
                break
            kept.append(line)
            used += len(line) + 1
        omitted = len(records) - len(kept)
        note = (
            f"\n[... {omitted} more records omitted; mine full file below ...]" if omitted else ""
        )
        excerpt_note = " (prose excerpted)" if prose_excerpted else ""
        return (
            f"{meta_line}Showing {len(kept)} of {len(records)} records{excerpt_note}:\n"
            + "\n".join(kept)
            + note
        )

    head_budget = int(budget * 0.85)
    tail_budget = budget - head_budget
    if len(content_str) <= head_budget + tail_budget:
        return content_str
    dropped = len(content_str) - head_budget - tail_budget
    return (
        f"{content_str[:head_budget]}\n"
        f"[... {dropped} chars omitted; mine full file below ...]\n"
        f"{content_str[-tail_budget:]}"
    )


def _inline_preview_spill_message(
    output: _CompactionTarget, *, fmt: OffloadFmt, sandbox_path: str
) -> ToolMessage:
    """Build a zero-LLM inline preview paired with a lossless workspace spill pointer."""
    preview = _inline_preview_body(output.content_str, COMPACTION_INLINE_HEAD_CHARS)
    size_kb = len(output.content_str) / 1024
    mine = (
        "prefer `query_json` (structured records) or `grep` (text)"
        if fmt in ("json", "jsonl")
        else "use `grep` to pull matching lines"
    )
    bulk_mining = (
        "`query_json` (filter/group_count_by/count_only) or `grep`"
        if fmt in ("json", "jsonl")
        else "`grep`"
    )
    fields = _record_fields(output.content_str)
    fields_line = f"[Record fields: {fields}]\n" if fields else ""
    body = (
        f"[{output.tool_name} preview ({size_kb:.1f} KB / {len(output.content_str)} chars, {output.reason})]\n"
        f"{preview}\n\n"
        f"[Full output stored at: {sandbox_path}]\n"
        f"{fields_line}"
        f"[Mine only the matching slice into context: "
        f"{OFFLOAD_BULK_SCRIPT_INSTRUCTION.format(path=sandbox_path, mining=bulk_mining)}. "
        f"For a single lookup, {mine}.]"
    )
    offload: OffloadInfo = _offload_kwargs(
        sandbox_path=sandbox_path,
        fmt=fmt,
        content_str=output.content_str,
        tool_name=output.tool_name,
    )
    log.info(
        f"{LogTag.AGENT} Compacted tool output with inline preview",
        tool_name=output.tool_name,
        content_chars=len(output.content_str),
        preview_chars=len(preview),
        sandbox_path=sandbox_path,
        reason=output.reason,
    )
    return ToolMessage(
        content=body,
        tool_call_id=output.tool_call_id,
        name=output.tool_name,
        status=output.status,
        additional_kwargs=mark_offload(
            {
                **output.existing_additional_kwargs,
                "workspace_path": sandbox_path,
                "original_length": len(output.content_str),
                "compacted": True,
                "compaction_reason": output.reason,
                "compaction_strategy": "inline_preview_workspace_spill",
            },
            offload,
        ),
    )


def _is_structured_json_payload(content_str: str) -> bool:
    """Return True when content_str is structured JSON (array, enveloped records, or JSON object)."""
    if extract_offload_records(content_str) is not None:
        return True
    stripped = content_str.lstrip()
    if not stripped or stripped[0] not in ("{", "["):
        return False
    try:
        parsed = json.loads(content_str)
    except (json.JSONDecodeError, TypeError, RecursionError):
        return False
    return isinstance(parsed, (dict, list))


async def compact_tool_output(
    output: ToolOutput,
    workspace: Workspace,
    policy: CompactionPolicy,
    *,
    context_usage: float,
    summary_llm: LanguageModelLike | None = None,
) -> ToolMessage | None:
    """Decide-and-compact a tool output. The one canonical compaction path.

    Workspace spill runs first as an OPTIONAL lossless step; an LLM digest
    is the in-context payload when summary_llm is supplied; deterministic
    preview and head+tail truncation are the degradation tiers. Returns
    None when the output should be kept as-is.
    """
    # Inline media can't be spilled and re-read — the block IS the payload;
    # each is already bounded at its producer (ImageCodec) and the request
    # boundary (MediaAdapter).
    if has_media_blocks(output.content):
        return None
    # Text-extract rather than str(): a media-free block list would otherwise
    # be sized/previewed as its Python repr.
    content_str = extract_text_content(output.content)
    tool_name = output.tool_name
    should, reason = should_compact_output(content_str, context_usage, policy)
    if not should:
        return None

    spilled = await _spill_if_possible(content_str, tool_name, workspace)
    target = _CompactionTarget(
        content_str=content_str,
        tool_name=tool_name,
        tool_call_id=output.tool_call_id,
        reason=reason,
        status=output.status,
        existing_additional_kwargs=output.existing_additional_kwargs or {},
    )

    if (
        not policy.always_persist
        and policy.max_records is None
        and context_usage < policy.compaction_threshold
    ):
        slimmed = slim_structured_payload(content_str, max_chars=policy.max_output_chars)
        if slimmed is not None and slimmed.slimmed_chars <= policy.max_output_chars:
            return _slimmed_inline_message(target, slimmed=slimmed, spilled=spilled)

    # Outputs under the LLM-digest threshold — or structured JSON/JSONL records
    # (whether spilled to disk or previewed inline when JuiceFS is unavailable) —
    # return a deterministic inline preview with zero extra model calls.
    if policy.llm_digest_min_chars > 0 and (
        len(content_str) <= policy.llm_digest_min_chars
        or (spilled is not None and spilled[0] in ("json", "jsonl"))
        or _is_structured_json_payload(content_str)
    ):
        if spilled is not None:
            return _inline_preview_spill_message(target, fmt=spilled[0], sandbox_path=spilled[1])
        return _inline_preview_unspilled_message(target)

    # Primary payload — the LLM digest. On failure this degrades to the
    # deterministic tiers below rather than failing the tool call.
    if summary_llm is not None:
        summary = await _llm_summarize_output(summary_llm, content_str, tool_name)
        if summary is not None:
            return _summarized_compact_message(target, summary=summary, spilled=spilled)

    if spilled is not None:
        return _stub_spill_message(target, fmt=spilled[0], sandbox_path=spilled[1])

    log.warning(
        f"{LogTag.AGENT} No spill and no LLM digest available; truncating in context",
        tool_name=tool_name,
    )
    return _truncate_in_context(target)


def as_tool_message_command(result: object) -> tuple[Command[str], ToolMessage] | None:
    """Return (result, its ToolMessage) when result is a Command carrying exactly one ToolMessage.

    None for anything else — a multi-message or message-less Command is not a
    tool output and must pass through untouched.
    """
    if not isinstance(result, Command) or not isinstance(result.update, dict):
        return None
    update: _ToolBindingState = cast(_ToolBindingState, result.update)
    messages = update.get("messages")
    if isinstance(messages, list) and len(messages) == 1 and isinstance(messages[0], ToolMessage):
        # cast: the isinstance check leaves Command's goto type unknown.
        return cast("Command[str]", result), messages[0]
    return None


def _merge_into_command(
    original: Command[str],
    bound: ToolMessage | Command[str],
    message: ToolMessage,
) -> Command[str]:
    """Write the compacted message (and any offload binds) back into original.

    Mutates the Command's own update dict rather than building a new Command, so
    a goto/resume the tool set survives compaction. selected_tool_ids is unioned,
    never replaced: the tool's own bindings and the offload miners both have to
    reach the model.
    """
    # A dict by construction — as_tool_message_command only matches that shape.
    update: _ToolBindingState = cast(_ToolBindingState, original.update)
    update["messages"] = [message]
    if isinstance(bound, Command) and isinstance(bound.update, dict):
        bound_update: _ToolBindingState = cast(_ToolBindingState, bound.update)
        extra = bound_update.get("selected_tool_ids") or []
        existing = update.get("selected_tool_ids") or []
        update["selected_tool_ids"] = [*existing, *(t for t in extra if t not in existing)]
    return original


class WorkspaceCompactionMiddleware(AgentMiddleware):
    """Compacts large tool outputs to the user's persistent workspace.

    Usage::

        middleware = WorkspaceCompactionMiddleware(
            max_output_chars=20000,
            compaction_threshold=0.65,
        )
    """

    def __init__(
        self,
        compaction_threshold: float = 0.65,
        max_output_chars: int = 20000,
        context_window: int = DEFAULT_MAX_TOKENS,
        summary_llm: LanguageModelLike | None = None,
        tool_rules: ToolRules | None = None,
        llm_digest_min_chars: int = 0,
    ) -> None:
        super().__init__()
        self.compaction_threshold = compaction_threshold
        self.max_output_chars = max_output_chars
        rules = tool_rules or ToolRules()
        self.always_persist_tools = rules.always_persist or []
        self.context_window = context_window
        self.excluded_tools = rules.excluded or set()
        self.max_output_records: Mapping[str, int] = rules.max_records or {}
        self.llm_digest_min_chars = llm_digest_min_chars
        # The graph's chat LLM. Invoked with the request's configurable bound
        # (same as the model node), so digests ride the conversation's model.
        self.summary_llm = summary_llm

    @override
    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[str]]],
    ) -> ToolMessage | Command[str]:
        result = await handler(request)

        # A tool that binds tools or drives the graph returns a Command wrapping a
        # ToolMessage (spawn_subagent, activate_integration); unwrapped it is never
        # compacted. Updated in place so any goto/resume it carries survives.
        matched = as_tool_message_command(result)
        command, message = matched if matched is not None else (None, result)
        if not isinstance(message, ToolMessage):
            return result

        call = raw_tool_call(request)
        # Integration tools run behind execute: exclusion, persistence and the
        # file's producer are the real tool's, never the proxy's.
        tool_name, _ = unwrap_execute_call(call.name, call.args)

        configurable: AgentConfigurable = runtime_configurable(request)
        thread_id = configurable.get("thread_id")

        # Same per-request routing the model node does: bind this request's
        # configurable so the digest rides the conversation's chosen model.
        summary_llm = self.summary_llm
        if summary_llm is not None and hasattr(summary_llm, "with_config"):
            summary_llm = summary_llm.with_config(configurable=configurable)

        compacted = await compact_tool_output(
            output=ToolOutput(
                content=message.content,
                tool_name=tool_name,
                tool_call_id=message.tool_call_id,
                status=message.status,
                existing_additional_kwargs=message.additional_kwargs,
            ),
            workspace=Workspace(
                user_id=configurable.get("user_id"),
                conversation_id=configurable.get("vfs_session_id") or thread_id,
            ),
            policy=CompactionPolicy(
                max_output_chars=self.max_output_chars,
                compaction_threshold=self.compaction_threshold,
                always_persist=tool_name in self.always_persist_tools,
                excluded=tool_name in self.excluded_tools,
                max_records=self.max_output_records.get(tool_name),
                llm_digest_min_chars=self.llm_digest_min_chars,
            ),
            context_usage=self._get_context_usage(request),
            summary_llm=summary_llm,
        )
        if compacted is not None:
            # The reply keeps the call's own name (execute), which providers match to the call,
            # and its artifact, which repeat-reuse reads without re-running the tool.
            if message.artifact is not None:
                message = compacted.model_copy(
                    update={"name": message.name, "artifact": message.artifact}
                )
            else:
                message = compacted.model_copy(update={"name": message.name})

        # Surface the file-mining tools on any offload marker the message carries.
        bound = self._bind_offload_tools(message, request)
        if command is None:
            return bound
        return _merge_into_command(command, bound, message)

    def _bind_offload_tools(
        self, result: ToolMessage, request: ToolCallRequest
    ) -> ToolMessage | Command[str]:
        """Append query_json/grep to selected_tool_ids if result carries an offload marker.

        Binds only the mining tools not already selected — selected_tool_ids is an
        append-only reducer, so this avoids re-binding the same tool every offload
        and never touches/overrides any other tool.
        """
        info = read_offload(result)
        if info is None:
            return result
        state: _ToolBindingState = cast(_ToolBindingState, request.state) or _ToolBindingState()
        already = set(state.get("selected_tool_ids", []) or [])
        to_bind = [name for name in tools_for_offload(info) if name not in already]
        if not to_bind:
            return result
        return Command[str](update={"messages": [result], "selected_tool_ids": to_bind})

    def _get_context_usage(self, request: ToolCallRequest) -> float:
        try:
            state: _ToolBindingState | None = cast("_ToolBindingState | None", request.state)
            if state is None:
                return 0.0
            window = run_input_window(self.context_window, runtime_configurable(request))
            # Equivalent under mutation: estimate_context_usage reads a missing list as empty.
            return estimate_context_usage(state.get("messages", []), window)  # pragma: no mutate
        except Exception as exc:
            # 0.0 reads as "context is empty", which is the one value that stops
            # compaction from ever triggering — never let that happen quietly.
            log.warning(
                f"{LogTag.AGENT} Context-usage estimate failed, treating as 0%",
                error=str(exc),
                error_type=type(exc).__name__,
            )
            return 0.0
