"""The single entry point every agent tier uses to build its run context.

Before this, comms and the four worker tiers each built their own dynamic-context
message, and the two implementations had already drifted far enough that
subagent per-turn content was landing in the byte-stable cache prefix. There is
now one function; a tier is an argument to it.
"""

import asyncio
from dataclasses import dataclass

from langchain_core.messages import SystemMessage

from app.agents.context.section_context import SectionContext
from app.agents.context.sections import Section, SectionId, sections_for
from app.agents.context.slots import (
    DYNAMIC_CONTEXT_MARKER,
    LEGACY_DYNAMIC_MARKER,
    MEMORY_RECALL_MARKER,
    PromptSlot,
    mark,
)
from app.agents.context.text import (
    APPROVALS_OFF_GUIDANCE,
    STABLE_SECTION_JOIN,
    VOLATILE_BLOCK_TRUNC_MARKER,
    VOLATILE_SECTION_JOIN,
)
from app.agents.context.tiers import AgentTier
from app.constants.log_tags import LogTag
from app.services.latency_metrics import (
    observe_context_assemble,
    observe_context_section_budget_exceeded,
    span,
)
from shared.py.wide_events import log


@dataclass(frozen=True)
class AssembledContext:
    """The two system messages a tier's dynamic context becomes.

    stable holds what changes only when the user edits a preference or
    connects an integration, and leads every request. volatile holds what was
    retrieved against this turn and is written into the thread with the turn,
    so later requests extend it rather than replace it. volatile is None
    when there is nothing per-turn to say.
    """

    stable: SystemMessage
    volatile: SystemMessage | None

    def messages(self) -> list[SystemMessage]:
        return [self.stable] if self.volatile is None else [self.stable, self.volatile]


#: Backstop against a pathological volatile block: every turn's block stays in the
#: thread until summarization folds it. Head (agenda/journal) and tail
#: (todo/run-binding directives) are kept.
VOLATILE_BLOCK_MAX_CHARS = 8_000
VOLATILE_BLOCK_HEAD_CHARS = 4_000
VOLATILE_BLOCK_TAIL_CHARS = 4_000


def _bounded(volatile_text: str) -> str:
    """Return the volatile block, clipped to :data:VOLATILE_BLOCK_MAX_CHARS."""
    if len(volatile_text) <= VOLATILE_BLOCK_MAX_CHARS:
        return volatile_text
    return (
        volatile_text[:VOLATILE_BLOCK_HEAD_CHARS]
        + VOLATILE_BLOCK_TRUNC_MARKER
        + volatile_text[-VOLATILE_BLOCK_TAIL_CHARS:]
    )


async def _render_section(section: Section, ctx: SectionContext) -> tuple[SectionId, str]:
    """Return a section's id alongside its rendered text, or its timeout fallback past budget.

    The id travels WITH the result: pairing bare strings back by position risked
    an invisible off-by-one landing in the byte-stable block. The budget is the
    one place a section is bounded; an overrun degrades to the section's fallback
    (empty unless the section needs to survive fail-closed), counted and logged.
    """
    with span() as elapsed:
        budget = asyncio.timeout(section.budget_seconds)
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
                budget_ms=section.budget_seconds * 1000,
                user_id=ctx.user_id,
            )
            return section.id, section.timeout_fallback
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
    volatile_text = _bounded(
        VOLATILE_SECTION_JOIN.join(
            text for section in volatile_sections if (text := rendered[section.id])
        )
    )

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
            "memory_recall_chars": len(volatile_text),
            "has_memory_recall": bool(volatile_text),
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
    )


async def assemble_context(ctx: SectionContext) -> AssembledContext:
    """Build the context ctx.tier hands its model — the one entry point for it.

    A persistent failure degrades to a byte-stable fallback (approvals-off
    guidance for worker tiers, empty otherwise) so it does not thrash the cache.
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
            stable=mark(
                SystemMessage(
                    content=(
                        APPROVALS_OFF_GUIDANCE
                        if ctx.tier in (AgentTier.EXECUTOR, AgentTier.SPAWN)
                        else ""
                    )
                ),
                DYNAMIC_CONTEXT_MARKER,
                LEGACY_DYNAMIC_MARKER,
            ),
            volatile=None,
        )
