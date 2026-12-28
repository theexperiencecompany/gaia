"""The single entry point every agent tier uses to build its run context.

Before this, comms and the four worker tiers each built their own dynamic-context
message, and the two implementations had already drifted far enough that
subagent per-turn content was landing in the byte-stable cache prefix. There is
now one function; a tier is an argument to it.
"""

import asyncio
from dataclasses import dataclass
import hashlib

from langchain_core.messages import SystemMessage

from app.agents.context.section_context import SectionContext
from app.agents.context.sections import Section, SectionId, sections_for
from app.agents.context.slots import (
    DYNAMIC_CONTEXT_MARKER,
    LEGACY_DYNAMIC_MARKER,
    MEMORY_RECALL_MARKER,
    SECTION_DEDUPE_MARKER,
    SECTION_DIGEST_MARKER,
    PromptSlot,
    mark,
)
from app.agents.context.text import (
    SECTION_CLIPPED_MARKER,
    STABLE_SECTION_JOIN,
    VOLATILE_SECTION_JOIN,
)
from app.constants.log_tags import LogTag
from app.services.latency_metrics import (
    observe_context_assemble,
    observe_context_section_budget_exceeded,
    span,
)
from shared.py.wide_events import log

_DEDUPE_SECTIONS: frozenset[SectionId] = frozenset(
    {
        SectionId.INTEGRATIONS_MANIFEST,
        SectionId.CORE_MEMORY,
        SectionId.AGENDA,
        SectionId.RECENT_ACTIVITY,
        SectionId.TODO_GUIDE,
        SectionId.OPEN_ITEMS,
        SectionId.TRACKED_TODOS,
        SectionId.EXECUTOR_STATUS,
    }
)

# Sent once by build_request when a previously non-empty live-state section goes empty,
# so stale items earlier in the append-only thread are visibly cleared without costing
# tokens on turns where the section was never populated or was already cleared.
CLEARED_DEDUPE_TEXT: dict[str, str] = {
    SectionId.INTEGRATIONS_MANIFEST.value: "Connected integrations: none.",
    SectionId.AGENDA.value: "Running agenda: empty.",
    SectionId.OPEN_ITEMS.value: (
        "Open items: none remaining (all earlier open questions and approvals are resolved)."
    ),
    SectionId.TRACKED_TODOS.value: "Active tracked todos: none remaining.",
}


def section_digest(text: str) -> str:
    """Short stable digest for cross-turn dedupe of slow-changing system sections."""
    return hashlib.blake2b(text.encode(), digest_size=4).hexdigest()


@dataclass(frozen=True)
class AssembledContext:
    """The system messages a tier's dynamic context becomes.

    stable holds what changes only when the user edits a preference or
    connects an integration, and leads every request. deduped holds
    slow-changing memory-core sections that stay in the thread and are skipped
    on later turns while unchanged. volatile holds what was retrieved against
    this turn and is written into the thread with the turn, so later requests
    extend it rather than replace it. volatile is None when empty.
    """

    stable: SystemMessage
    volatile: SystemMessage | None
    deduped: tuple[SystemMessage, ...] = ()

    def messages(self) -> list[SystemMessage]:
        base = [self.stable, *self.deduped]
        return base if self.volatile is None else [*base, self.volatile]


async def _render_section(section: Section, ctx: SectionContext) -> tuple[SectionId, str]:
    """Return a section's id alongside its rendered text, or "" past its budget.

    The id travels WITH the result: pairing bare strings back by position risked
    an invisible off-by-one landing in the byte-stable block. The budget is the
    one place a section is bounded; an overrun degrades to empty, counted and logged.
    """
    with span() as elapsed:
        limit = section.budget_for(ctx.tier)
        budget = asyncio.timeout(limit)
        try:
            async with budget:
                return section.id, await section.fetch(ctx)
        except TimeoutError:
            if not budget.expired():
                raise
            observe_context_section_budget_exceeded(section=section.id.value)
            log.warning(
                f"{LogTag.AGENT} Context section exceeded its budget",
                section=section.id.value,
                tier=ctx.tier.value,
                budget_ms=limit * 1000,
                user_id=ctx.user_id,
            )
            return section.id, ""
        finally:
            observe_context_assemble(elapsed(), stage=f"section:{section.id}")


async def _gather_sections(ctx: SectionContext) -> AssembledContext:
    """Gather every section that applies to ctx.tier and slot the results.

    A section that fails returns "" rather than raising (see
    fetchers), so a degraded context never costs the user their turn.
    """
    stable_sections = sections_for(ctx.tier, PromptSlot.DYNAMIC_STABLE)
    volatile_sections = sections_for(ctx.tier, PromptSlot.MEMORY_RECALL)

    with span() as elapsed_total:
        try:
            rendered = dict(
                await asyncio.gather(
                    *(
                        _render_section(section, ctx)
                        for section in (*stable_sections, *volatile_sections)
                    )
                )
            )
        finally:
            observe_context_assemble(elapsed_total(), stage="total")

    stable_text = STABLE_SECTION_JOIN.join(
        text for section in stable_sections if (text := rendered[section.id])
    )
    # Every turn's block stays in the thread until summarization folds it, so each section keeps
    # to its own length: one cut over the joined block took whatever sat in its middle.
    clipped = [s for s in volatile_sections if len(rendered[s.id]) > s.max_chars]
    for section in clipped:
        rendered[section.id] = rendered[section.id][: section.max_chars] + SECTION_CLIPPED_MARKER
    deduped: list[SystemMessage] = []
    deduped_chars = 0
    for section in volatile_sections:
        if section.id not in _DEDUPE_SECTIONS:
            continue
        text = rendered[section.id]
        if not text:
            if section.id.value in CLEARED_DEDUPE_TEXT:
                deduped.append(
                    SystemMessage(
                        content="",
                        additional_kwargs={
                            SECTION_DEDUPE_MARKER: section.id.value,
                            SECTION_DIGEST_MARKER: "",
                        },
                    )
                )
            continue
        msg = SystemMessage(
            content=text,
            additional_kwargs={
                SECTION_DEDUPE_MARKER: section.id.value,
                SECTION_DIGEST_MARKER: section_digest(text),
            },
        )
        deduped.append(msg)
        deduped_chars += len(text)
    volatile_text = VOLATILE_SECTION_JOIN.join(
        text
        for section in volatile_sections
        if section.id not in _DEDUPE_SECTIONS and (text := rendered[section.id])
    )
    total_recall_chars = deduped_chars + len(volatile_text)

    log.set(
        dynamic_context={
            "tier": ctx.tier.value,
            "source": ctx.source,
            "has_core_memory": bool(rendered.get(SectionId.CORE_MEMORY)),
            "has_memories": bool(
                rendered.get(SectionId.MEMORY_RECALL) or rendered.get(SectionId.FAST_MEMORY_RECALL)
            ),
            "has_gaia_knowledge": bool(rendered.get(SectionId.GAIA_KNOWLEDGE)),
            "has_skills": bool(rendered.get(SectionId.SKILLS)),
            "has_active_todo": bool(ctx.active_todo_id),
            "execution_mode": ctx.execution_mode,
            "stable_chars": len(stable_text),
            "memory_recall_chars": total_recall_chars,
            "has_memory_recall": bool(total_recall_chars),
            "clipped_sections": [section.id.value for section in clipped],
        }
    )

    return AssembledContext(
        stable=mark(
            SystemMessage(content=stable_text),
            DYNAMIC_CONTEXT_MARKER,
            # Threads checkpointed before the split resolve on this key.
            LEGACY_DYNAMIC_MARKER,
        ),
        volatile=(
            mark(SystemMessage(content=volatile_text), MEMORY_RECALL_MARKER)
            if volatile_text
            else None
        ),
        deduped=tuple(deduped),
    )


async def assemble_context(ctx: SectionContext) -> AssembledContext:
    """Build the context ctx.tier hands its model — the one entry point for it.

    Degrades to an empty stable block if the gather itself fails: byte-stable so a
    persistent failure does not thrash the prompt cache.
    """
    try:
        return await _gather_sections(ctx)
    except Exception as e:
        log.error(
            f"{LogTag.AGENT} Error assembling agent context",
            error=str(e),
            error_type=type(e).__name__,
            tier=ctx.tier.value,
            user_id=ctx.user_id,
        )
        return AssembledContext(
            stable=mark(SystemMessage(content=""), DYNAMIC_CONTEXT_MARKER, LEGACY_DYNAMIC_MARKER),
            volatile=None,
        )
