"""Every piece of context an agent can be given, declared once.

A section says three things: which slot it belongs in, which tiers get it,
and how to fetch its text. Tier differences are rows in :data:SECTIONS
rather than branches in five separate builders.

The slot each section declares is correctness-critical: text depending on
the current query/turn is volatile (MEMORY_RECALL, written into the thread
with its turn); text that only changes on preference/integration edits is
stable (DYNAMIC_STABLE, leading every request). Getting that backwards
silently destroys the prompt cache.
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum

from app.agents.context.fetchers import (
    build_active_todo_banner,
    build_agenda_block,
    build_background_banner,
    build_connected_devices_manifest,
    build_connected_integrations_manifest,
    build_core_memory_block,
    build_fast_recall_block,
    build_gaia_knowledge_block,
    build_mascot_look_block,
    build_memory_recall_block,
    build_new_user_guidance_block,
    build_open_items_block,
    build_recent_activity_block,
    build_said_before_block,
    build_todo_guide_block,
    build_tracked_todos_block,
    build_workspace_session_banner,
)
from app.agents.context.live_work import build_executor_status_block, build_running_elsewhere_block
from app.agents.context.section_context import SectionContext
from app.agents.context.slots import PromptSlot
from app.agents.context.text import (
    APPROVAL_GATE_RULE,
    COMMS_MULTI_ACCOUNT_NOTE,
    CONNECTED_DEVICES_HEADER,
    CONNECTED_INTEGRATIONS_HEADER,
    EXECUTOR_ACTIVATION_CONNECTED_INTEGRATIONS_HEADER,
    EXECUTOR_CONNECTED_DEVICES_HEADER,
    MULTI_ACCOUNT_INSTRUCTION,
)
from app.agents.context.tiers import ALL_TIERS, WORKER_TIERS, AgentTier
from app.agents.prompts.comms_prompts import COMMS_VOICE_REMINDER
from app.agents.prompts.user_instructions_prompts import render_user_instructions
from app.agents.skills.discovery import get_available_skills_text
from app.agents.workspace.skill_loader import target_to_subagent
from app.agents.workspace.system_docs import integration_skills_block
from app.constants.chat import USER_CHAT_SOURCES
from app.constants.context import (
    CONTEXT_SECTION_BUDGET_SECONDS,
    CONTEXT_SECTION_MAX_CHARS,
    NEEDED_SECTION_BUDGET_SECONDS,
)
from app.constants.log_tags import LogTag
from app.constants.memory import (
    FAST_RECALL_BUDGET_SECONDS,
    MEMORY_RECALL_BUDGET_SECONDS,
    SAID_BEFORE_BUDGET_SECONDS,
)
from app.constants.skills import EXECUTOR_SUBAGENT_ID
from app.models.chat_models import BOT_CONVERSATION_SOURCES, ConversationSource
from app.models.user_instructions_models import GLOBAL_INSTRUCTIONS_SCOPE
from app.services.user_instructions_service import get_instructions
from app.utils.user_preferences_utils import format_user_preferences_for_agent
from shared.py.wide_events import log

SectionFetch = Callable[[SectionContext], Awaitable[str]]


class SectionId(StrEnum):
    """Every section, named once: the table declares by it and readers look a section up by it."""

    PLATFORM_BANNER = "platform_banner"
    EXECUTOR_PLATFORM = "executor_platform"
    MASCOT_LOOK = "mascot_look"
    USER_IDENTITY = "user_identity"
    USER_PREFS = "user_prefs"
    GLOBAL_INSTRUCTIONS = "global_instructions"
    APPROVALS_GUIDANCE = "approvals_guidance"
    NEW_USER_GUIDANCE = "new_user_guidance"
    WORKSPACE_SESSION = "workspace_session"
    INTEGRATIONS_MANIFEST = "integrations_manifest"
    CONNECTED_DEVICES = "connected_devices"
    SKILLS = "skills"
    OPEN_ITEMS = "open_items"
    CORE_MEMORY = "core_memory"
    AGENDA = "agenda"
    RECENT_ACTIVITY = "recent_activity"
    TODO_GUIDE = "todo_guide"
    MEMORY_RECALL = "memory_recall"
    FAST_MEMORY_RECALL = "fast_memory_recall"
    SAID_BEFORE = "said_before"
    GAIA_KNOWLEDGE = "gaia_knowledge"
    TRACKED_TODOS = "tracked_todos"
    EXECUTOR_STATUS = "executor_status"
    RUNNING_ELSEWHERE = "running_elsewhere"
    VOICE_REMINDER = "voice_reminder"
    BG_BANNER = "bg_banner"
    ACTIVE_TODO_BANNER = "active_todo_banner"


@dataclass(frozen=True)
class Section:
    """One declared piece of context."""

    id: SectionId
    slot: PromptSlot
    applies_to: frozenset[AgentTier]
    #: Position within the slot. Sparse so a section can be inserted between two
    #: existing ones without renumbering the table.
    order: int
    fetch: SectionFetch
    #: Longest the assembly waits on fetch; past it the section renders empty,
    #: counted and logged, and the turn goes on without it.
    budget_seconds: float = CONTEXT_SECTION_BUDGET_SECONDS
    #: Longest text a per-turn section puts in the thread; the rest is cut, marked and logged.
    max_chars: int = CONTEXT_SECTION_MAX_CHARS
    #: Optional per-tier budget overrides, e.g. capping a comms lookup tighter than worker tiers.
    tier_budgets: tuple[tuple[AgentTier, float], ...] = ()

    def applies(self, tier: AgentTier) -> bool:
        return tier in self.applies_to

    def budget_for(self, tier: AgentTier) -> float:
        for budget_tier, limit in self.tier_budgets:
            if budget_tier is tier:
                return limit
        return self.budget_seconds


# --- stable sections: change on a preference edit or a connect, not per turn ---


async def _platform_banner(ctx: SectionContext) -> str:
    """Build the banner naming which messaging app comms is replying in.

    The model cannot read configurable directly, so this is the only way it
    learns the platform. Applies to bot channels only, not web/mobile/desktop.
    """
    source = ConversationSource.coerce(ctx.source)
    if source is None or source not in BOT_CONVERSATION_SOURCES:
        return ""
    name = source.display_name
    return (
        f"You are chatting with the user in their {name} chat right now. "
        f"Write like a normal {name} message: plain text, short, no markdown "
        "tables or rich cards."
    )


async def _executor_platform(ctx: SectionContext) -> str:
    """State the platform the user is on, which decides the executor's output formats.

    Desktop tools are named only on desktop: retrieval already gates them by
    source, so naming them for every channel cost tokens off-desktop.
    """
    source = ConversationSource.coerce(ctx.source)
    if source is None or source not in USER_CHAT_SOURCES:
        return ""
    if source is ConversationSource.MCP:
        return (
            "The user is in an outside AI app connected over MCP, and your reply reaches them "
            "through that app's model as plain text. You MAY generate document files (PDF, "
            "DOCX, PPTX, XLSX, CSV) in `artifacts/` and hand each over by its heygaia.link; "
            "do NOT create HTML pages, rich cards or components."
        )
    line = f"The user is on {source.display_name}."
    if source is ConversationSource.DESKTOP:
        line += (
            " Desktop tools are available (discover them with retrieve_tools): "
            "take_screenshot, read_clipboard/write_clipboard, open_app, open_url, "
            "list_windows. Use take_screenshot whenever the user references what "
            "they are currently looking at."
        )
    return line


async def _user_identity(ctx: SectionContext) -> str:
    lines = []
    if ctx.user_name:
        lines.append(f"User Name: {ctx.user_name}")
    # Only the static home zone lives here. The clock itself rides a
    # HumanMessage — a minute-ticking byte in this block would reset the cache
    # boundary on every call.
    if ctx.user_timezone:
        lines.append(f"User Timezone: {ctx.user_timezone}")
    return "\n".join(lines)


async def _user_prefs(ctx: SectionContext) -> str:
    if not (ctx.user_preferences or ctx.writing_style):
        return ""
    formatted = format_user_preferences_for_agent(
        ctx.user_preferences or {}, writing_style=ctx.writing_style
    )
    return f"User Preferences:\n{formatted}" if formatted else ""


async def _integrations_manifest(ctx: SectionContext) -> str:
    if not ctx.user_id:
        return ""
    if ctx.tier is not AgentTier.EXECUTOR:
        header, account_guidance = CONNECTED_INTEGRATIONS_HEADER, COMMS_MULTI_ACCOUNT_NOTE
    else:
        header = EXECUTOR_ACTIVATION_CONNECTED_INTEGRATIONS_HEADER
        account_guidance = MULTI_ACCOUNT_INSTRUCTION
    return await build_connected_integrations_manifest(
        ctx.user_id, header=header, account_guidance=account_guidance
    )


async def _connected_devices(ctx: SectionContext) -> str:
    if not ctx.user_id:
        return ""
    header = (
        EXECUTOR_CONNECTED_DEVICES_HEADER
        if ctx.tier is AgentTier.EXECUTOR
        else CONNECTED_DEVICES_HEADER
    )
    return await build_connected_devices_manifest(ctx.user_id, header=header)


async def _global_instructions(ctx: SectionContext) -> str:
    if not ctx.user_id:
        return ""
    try:
        content = await get_instructions(ctx.user_id, GLOBAL_INSTRUCTIONS_SCOPE)
    except Exception as e:
        log.warning(
            f"{LogTag.AGENT} Failed to fetch user instructions",
            scope=GLOBAL_INSTRUCTIONS_SCOPE,
            user_id=ctx.user_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        return ""
    return render_user_instructions(GLOBAL_INSTRUCTIONS_SCOPE, content) if content else ""


async def _approval_gate_guidance(ctx: SectionContext) -> str:
    """Return the approval-gate rule for worker tiers."""
    return APPROVAL_GATE_RULE if ctx.user_id else ""


async def _skills(ctx: SectionContext) -> str:
    """Installable skills, plus this subagent's integration-specific ones."""
    if not ctx.user_id:
        return ""
    block = ""
    try:
        # Inner deadline: a slow remote lookup must not eat the section budget and
        # take the locally rendered integration indexes below with it.
        block = await asyncio.wait_for(
            get_available_skills_text(
                user_id=ctx.user_id, agent_name=ctx.subagent_id or EXECUTOR_SUBAGENT_ID
            ),
            timeout=0.8,
        )
    except Exception as e:
        log.warning(
            f"{LogTag.AGENT} Error injecting installable skills",
            user_id=ctx.user_id,
            error_type=type(e).__name__,
            error=str(e),
        )
    appended: set[str] = set()
    if ctx.subagent_id:
        # ``subagent_id`` carries the agent_name ("docgen_agent") but
        # skills_by_subagent is keyed by the subagent id ("docgen"). Mapped the
        # same way the loader builds those keys, or this silently finds nothing.
        target = target_to_subagent(ctx.subagent_id)
        if integration_block := integration_skills_block(target):
            block = f"{block}\n\n{integration_block}" if block else integration_block
            appended.add(target)
    for skill_id in ctx.skill_integration_ids:
        if skill_id in appended:
            continue
        if integration_block := integration_skills_block(skill_id):
            block = f"{block}\n\n{integration_block}" if block else integration_block
            appended.add(skill_id)
    return block


# --- volatile sections: retrieved against this turn, churn turn to turn -------


async def _voice_reminder(ctx: SectionContext) -> str:
    """Return GAIA's voice for a reply the user reads; an outside app's model or a background run gets none."""
    if ctx.source == ConversationSource.MCP or ctx.execution_mode == "background":
        return ""
    return COMMS_VOICE_REMINDER


#: Tiers that carry personal memory, todos, open items, and GAIA knowledge.
#: Spawned subagents are disposable task slices briefed by their parent.
_PERSONAL_TIERS = ALL_TIERS - {AgentTier.SPAWN}
_PERSONAL_WORKER_TIERS = WORKER_TIERS - {AgentTier.SPAWN}

#: The section × tier table. Ordering within a slot is by ``order``; the two
#: run banners deliberately sort last so their directives land with recency,
#: immediately before the conversation begins.
SECTIONS: tuple[Section, ...] = (
    Section(
        SectionId.PLATFORM_BANNER,
        PromptSlot.DYNAMIC_STABLE,
        frozenset({AgentTier.COMMS}),
        5,
        _platform_banner,
    ),
    Section(
        SectionId.EXECUTOR_PLATFORM,
        PromptSlot.DYNAMIC_STABLE,
        frozenset({AgentTier.EXECUTOR}),
        5,
        _executor_platform,
    ),
    # The name and outfit the user gave their GAIA, so it can answer to them.
    Section(
        SectionId.MASCOT_LOOK,
        PromptSlot.DYNAMIC_STABLE,
        frozenset({AgentTier.COMMS}),
        7,
        build_mascot_look_block,
    ),
    Section(SectionId.USER_IDENTITY, PromptSlot.DYNAMIC_STABLE, ALL_TIERS, 10, _user_identity),
    Section(SectionId.USER_PREFS, PromptSlot.DYNAMIC_STABLE, ALL_TIERS, 20, _user_prefs),
    Section(
        SectionId.GLOBAL_INSTRUCTIONS,
        PromptSlot.DYNAMIC_STABLE,
        ALL_TIERS,
        22,
        _global_instructions,
        budget_seconds=NEEDED_SECTION_BUDGET_SECONDS,
    ),
    # Only the tiers that call write tools can act on this; comms delegates and
    # the approval gate is the one confirmation.
    Section(
        SectionId.APPROVALS_GUIDANCE,
        PromptSlot.DYNAMIC_STABLE,
        frozenset({AgentTier.EXECUTOR, AgentTier.SPAWN}),
        23,
        _approval_gate_guidance,
    ),
    # Comms only: the executor never opens a conversation. Stable rather than
    # volatile since it's a pure function of signup answers plus a slow
    # counter, byte-identical until the user outgrows it.
    Section(
        SectionId.NEW_USER_GUIDANCE,
        PromptSlot.DYNAMIC_STABLE,
        frozenset({AgentTier.COMMS}),
        25,
        build_new_user_guidance_block,
    ),
    # Deduped in MEMORY_RECALL so mid-chat OAuth connects append a tail delta
    # instead of rewriting the leading prefix and busting the conversation cache.
    Section(
        SectionId.INTEGRATIONS_MANIFEST,
        PromptSlot.MEMORY_RECALL,
        frozenset({AgentTier.COMMS, AgentTier.EXECUTOR}),
        1,
        _integrations_manifest,
        budget_seconds=NEEDED_SECTION_BUDGET_SECONDS,
    ),
    Section(
        SectionId.CONNECTED_DEVICES,
        PromptSlot.DYNAMIC_STABLE,
        frozenset({AgentTier.COMMS, AgentTier.EXECUTOR}),
        45,
        _connected_devices,
        budget_seconds=NEEDED_SECTION_BUDGET_SECONDS,
    ),
    # Capability info, not retrieval: pure function of user + agent, Redis-
    # cached 12h (was re-read every worker call in the volatile slot). Same
    # once-per-change prefix-invalidation trade integrations_manifest makes.
    Section(SectionId.SKILLS, PromptSlot.DYNAMIC_STABLE, WORKER_TIERS, 70, _skills),
    # What waits on the user: ledger and question state that changes on decisions and
    # answers, not per turn. Lives in MEMORY_CORE (deduped) so approvals/questions or
    # age flips never invalidate DYNAMIC_STABLE or the shared conversation prefix.
    Section(
        SectionId.OPEN_ITEMS,
        PromptSlot.MEMORY_RECALL,
        _PERSONAL_TIERS,
        75,
        build_open_items_block,
        budget_seconds=NEEDED_SECTION_BUDGET_SECONDS,
    ),
    # Names this run's own folder, so it stays out of the block a user's runs share.
    Section(
        SectionId.WORKSPACE_SESSION,
        PromptSlot.MEMORY_RECALL,
        WORKER_TIERS,
        2,
        build_workspace_session_banner,
    ),
    # The memory core's documents, not the whole core: the agenda and the
    # activity journal are split off into their own volatile section, because
    # they are rewritten every turn and would otherwise churn the cached prefix.
    Section(
        SectionId.CORE_MEMORY,
        PromptSlot.MEMORY_RECALL,
        _PERSONAL_TIERS,
        5,
        build_core_memory_block,
        max_chars=5_000,
    ),
    Section(
        SectionId.AGENDA,
        PromptSlot.MEMORY_RECALL,
        _PERSONAL_TIERS,
        10,
        build_agenda_block,
        max_chars=1_200,
    ),
    Section(
        SectionId.RECENT_ACTIVITY,
        PromptSlot.MEMORY_RECALL,
        _PERSONAL_TIERS,
        12,
        build_recent_activity_block,
        max_chars=1_200,
    ),
    Section(
        SectionId.TODO_GUIDE,
        PromptSlot.MEMORY_RECALL,
        frozenset({AgentTier.EXECUTOR}),
        15,
        build_todo_guide_block,
        max_chars=12_000,
    ),
    # Comms answers the user, so its memories come from the fast lane and never
    # hold up the reply; the worker tiers run off that path and keep deep recall.
    Section(
        SectionId.FAST_MEMORY_RECALL,
        PromptSlot.MEMORY_RECALL,
        frozenset({AgentTier.COMMS}),
        20,
        build_fast_recall_block,
        max_chars=1_000,
        budget_seconds=FAST_RECALL_BUDGET_SECONDS,
    ),
    Section(
        SectionId.MEMORY_RECALL,
        PromptSlot.MEMORY_RECALL,
        _PERSONAL_WORKER_TIERS,
        20,
        build_memory_recall_block,
        budget_seconds=MEMORY_RECALL_BUDGET_SECONDS,
    ),
    Section(
        SectionId.SAID_BEFORE,
        PromptSlot.MEMORY_RECALL,
        _PERSONAL_TIERS,
        25,
        build_said_before_block,
        max_chars=1_500,
        budget_seconds=SAID_BEFORE_BUDGET_SECONDS,
        tier_budgets=((AgentTier.COMMS, FAST_RECALL_BUDGET_SECONDS),),
    ),
    Section(
        SectionId.GAIA_KNOWLEDGE,
        PromptSlot.MEMORY_RECALL,
        _PERSONAL_TIERS,
        30,
        build_gaia_knowledge_block,
    ),
    Section(
        SectionId.TRACKED_TODOS,
        PromptSlot.MEMORY_RECALL,
        _PERSONAL_TIERS,
        50,
        build_tracked_todos_block,
    ),
    # Live state of work running beside the chat, read once as the turn starts.
    Section(
        SectionId.EXECUTOR_STATUS,
        PromptSlot.MEMORY_RECALL,
        frozenset({AgentTier.COMMS}),
        54,
        build_executor_status_block,
    ),
    # Nothing at all while nothing runs elsewhere, so an ordinary turn pays no tokens for it.
    Section(
        SectionId.RUNNING_ELSEWHERE,
        PromptSlot.MEMORY_RECALL,
        frozenset({AgentTier.COMMS}),
        55,
        build_running_elsewhere_block,
    ),
    # After everything recalled, so the voice is the last thing read before the user's message.
    Section(
        SectionId.VOICE_REMINDER,
        PromptSlot.MEMORY_RECALL,
        frozenset({AgentTier.COMMS}),
        58,
        _voice_reminder,
    ),
    Section(SectionId.BG_BANNER, PromptSlot.MEMORY_RECALL, ALL_TIERS, 60, build_background_banner),
    Section(
        SectionId.ACTIVE_TODO_BANNER,
        PromptSlot.MEMORY_RECALL,
        ALL_TIERS,
        70,
        build_active_todo_banner,
    ),
)


def sections_for(tier: AgentTier, slot: PromptSlot) -> list[Section]:
    """Return the sections tier gets in slot, in intra-slot order."""
    return sorted(
        (s for s in SECTIONS if s.slot is slot and s.applies(tier)), key=lambda s: s.order
    )
