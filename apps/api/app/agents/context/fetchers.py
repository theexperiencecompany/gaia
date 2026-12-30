"""The section bodies: what each piece of context actually renders to.

Each takes the whole SectionContext and returns rendered text or "" —
never raises. That is deliberate and is the one place in this codebase where
swallowing is correct: a context section is enrichment, and failing a user's
whole turn because a recall query timed out trades a degraded answer for no
answer. Every swallow logs the cause, so the failure is visible in the wide
event rather than silent.

A section whose text is nothing but one of these reads is registered against it
directly in sections.SECTIONS; only a section that genuinely branches keeps
a body of its own next to the table.
"""

import asyncio
from datetime import UTC, datetime
from enum import StrEnum
import functools
import re
from time import monotonic
from typing import Final, cast

from app.agents.context.section_context import SectionContext
from app.agents.context.text import (
    BACKGROUND_EXECUTION_BANNER,
    BUILTIN_CAPABILITY_OVERLAPS,
    BUILTIN_OVERLAP_LINE,
    CORE_MEMORY_HEADER,
    GAIA_KNOWLEDGE_HEADER,
    MASCOT_LOOK_NOTE,
    MASCOT_NAME_LINE,
    MASCOT_SHELL_LINE,
    MASCOT_WORN_LINE,
    MEMORY_IS_PAST_NOTE,
    MEMORY_RECALL_HEADER,
    MULTI_ACCOUNT_INSTRUCTION,
    SAID_BEFORE_HEADER,
)
from app.agents.context.tiers import AgentTier
from app.agents.prompts.new_user_prompts import (
    NewUserFacts,
    build_new_user_guidance,
    build_signup_background,
)
from app.agents.prompts.todo_prompts import TODO_SYSTEM_PROMPT
from app.agents.workspace.paths import session_dir
from app.config.oauth_config import get_integration_by_id
from app.constants.hil import OPEN_ITEMS_SHOWN
from app.constants.log_tags import LogTag
from app.constants.mascot import MASCOT_DEFAULT_NAME, MascotSkin
from app.constants.memory import (
    COMMS_SAID_BEFORE,
    COMMS_SAID_BEFORE_MAX_CHARS,
    COMMS_SAID_BEFORE_MIN_SIMILARITY,
    EXECUTOR_SAID_BEFORE,
    EXECUTOR_SAID_BEFORE_MAX_CHARS,
    EXECUTOR_SAID_BEFORE_MIN_SIMILARITY,
    MEMORY_RECALL_BLOCK_LIMIT,
    PROMPT_MEMORY_NOTE_MAX_CHARS,
)
from app.constants.tool_labels import humanize_tool_name
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.todos import todo_repository
from app.db.vector.knowledge_catalog import search_knowledge
from app.memory import fast_recall, retrieval
from app.memory.context import AGENDA_HEADING, RECENT_ACTIVITY_HEADING
from app.memory.engine import memory_engine
from app.memory.mappers import entry_to_note
from app.models.memory_models import MemorySearchResult
from app.models.onboarding_models import PersistedTriageSummary
from app.models.todo_models import TodoDocument
from app.models.user_models import BioStatus, OnboardingNeed, OnboardingSubdocument
from app.services.device.device_service import (
    get_device_manifest,
)
from app.services.hil.open_items import OpenItem, open_items
from app.services.hil.prompts import (
    OPEN_ITEMS_ANSWER_LINE,
    OPEN_ITEMS_HEADER,
    OPEN_ITEMS_REVOKE_LINE,
)
from app.services.integrations.integration_accounts import (
    describe_account,
    get_account_record,
    list_account_records,
)
from app.services.integrations.user_integrations import (
    ConnectedIntegration,
    get_connected_integrations_named,
)
from app.services.onboarding.first_question import seeded_chips
from app.services.storage._vfs_common import folder_name
from app.services.tools.tools_service import get_integration_tool_list
from app.services.tracked_todo_service import tracked_todo_service
from app.services.user_mascot import get_mascot
from app.utils.artifact_utils import FILE_LINKS
from app.utils.request_coalescing import coalesce_request
from app.utils.user_preferences_utils import OnboardingPreferencesRecord
from shared.py.wide_events import log


def _split_off_section(context: str, heading: str) -> tuple[str, str]:
    """Split a heading's section off the memory core.

    Returns (everything before the heading, the section body). A heading is
    matched at the very start too, not only after a blank line: a user with
    no stable documents OPENS with a churning section.
    """
    if context.startswith(heading):
        return "", context[len(heading) :]
    marker = f"\n\n{heading}"
    if marker in context:
        before, body = context.split(marker, 1)
        return before, body
    return context, ""


async def _fetch_core_context(user_id: str) -> str:
    """Read the memory core once, or an empty string.

    Redis-cached inside the engine and invalidated on ingestion; the swallow logs
    its cause so a degraded core is visible in the wide event.
    """
    try:
        return await memory_engine.get_core_context(user_id)
    except Exception as e:
        log.warning(
            "Error retrieving core memory context",
            error=str(e),
            error_type=type(e).__name__,
            user_id=user_id,
        )
        return ""


async def _core_context(user_id: str | None) -> str:
    """Return the memory core as the engine renders it, or an empty string.

    Coalesced over the two sections built from it: an assembly pays the core read
    once, and a later assembly reads afresh — sharing, not TTL caching.
    """
    if not user_id:
        return ""
    return await coalesce_request(
        f"context_core_memory:{user_id}", functools.partial(_fetch_core_context, user_id)
    )


def _split_core_context(core_context: str) -> tuple[str, str, str]:
    """(stable documents, agenda, recent activity).

    Split from the BACK. get_core_context emits the agenda BEFORE the
    journal, so splitting on the agenda first hands back everything to its right
    — the journal included — as "the agenda", and the journal's own split then
    finds nothing left to match.
    """
    core_context, activity = _split_off_section(core_context, RECENT_ACTIVITY_HEADING)
    core_context, agenda = _split_off_section(core_context, AGENDA_HEADING)
    return core_context, agenda, activity


async def build_core_memory_block(ctx: SectionContext) -> str:
    """Build the document half of the memory core (identity, preferences, routines).

    Deliberately in the volatile TAIL, not the cached prefix: consolidation
    rewrites them DURING conversations, and inside the prefix each rewrite
    pushed the whole conversation out of cache (measured: moving them behind
    the conversation took comms 46.0% -> 59.3%, executor 64.8% -> 75.8%).
    """
    documents, _agenda, _activity = _split_core_context(await _core_context(ctx.user_id))
    return f"{CORE_MEMORY_HEADER}\n{documents}" if documents else ""


async def build_agenda_block(ctx: SectionContext) -> str:
    """Build the user's open agenda block, deduped independently from daily activity churn."""
    _documents, agenda, _activity = _split_core_context(await _core_context(ctx.user_id))
    return f"{AGENDA_HEADING}{agenda}" if agenda else ""


async def build_recent_activity_block(ctx: SectionContext) -> str:
    """Build the recent activity journal block, separated from agenda so daily entries don't re-emit agenda."""
    _documents, _agenda, activity = _split_core_context(await _core_context(ctx.user_id))
    if not activity:
        return ""
    # The journal is where a finished task shows up, so it says what it is.
    return f"{RECENT_ACTIVITY_HEADING}\n{MEMORY_IS_PAST_NOTE}{activity}"


async def _recall(user_id: str, query: str) -> MemorySearchResult | None:
    try:
        return await memory_engine.recall(user_id, query, limit=MEMORY_RECALL_BLOCK_LIMIT)
    except Exception as e:
        log.warning(
            "Error retrieving memories",
            error=str(e),
            error_type=type(e).__name__,
            user_id=user_id,
        )
        return None


_ANAPHORIC_REF_RE: Final = re.compile(
    r"\b(?:it|its|that|this|those|these|them|they|their|him|his|her|hers|he|she|"
    r"the (?:email|message|thread|meeting|event|doc|document|draft|file|todo|task|reminder))\b",
    re.IGNORECASE,
)


def _is_substantive_request_query(query: str) -> bool:
    """Return whether request_query carries standalone signal (no unresolved pronouns) to skip brief recall."""
    stripped = query.strip()
    if _is_trivial_ack(stripped) or _ANAPHORIC_REF_RE.search(stripped):
        return False
    return len(stripped) >= 12 and len(stripped.split()) >= 3


async def _recall_for_turn(ctx: SectionContext) -> MemorySearchResult | None:
    """Recall on the user's request; recall on query only when request_query was short/anaphoric.

    A short request recalls in well under a second; a brief runs to thousands of chars
    and triggers a cold hosted embedding on every delegated turn. The brief earns its
    own recall only when the request itself was empty or anaphoric ("yes do it").
    """
    if not ctx.user_id:
        return None
    has_live = await fast_recall.user_has_live_memories(ctx.user_id)
    note_user_live_memories(ctx.user_id, has_live)
    if not has_live:
        return None
    if ctx.request_query and ctx.request_query != ctx.query:
        shared = await _recall(ctx.user_id, ctx.request_query)
        reused = shared is not None and (
            shared.has_confident_match or _is_substantive_request_query(ctx.request_query)
        )
        log.set_ns("dynamic_context", memory_recall_reused=reused)
        if reused:
            return shared
    if not ctx.query:
        return None
    return await _recall(ctx.user_id, ctx.query)


async def build_memory_recall_block(ctx: SectionContext) -> str:
    """Memories relevant to this turn, dated.

    Rendered through entry_to_note so the agent can reason about *when*
    something happened — "how long ago", "which came first" — directly from the
    injected text instead of having to ask.
    """
    results = await _recall_for_turn(ctx)
    if results is None or not results.memories:
        return ""
    log.info("Added memories to context", memories_count=len(results.memories))
    notes = "\n".join(f"- {entry_to_note(mem)}" for mem in results.memories)
    return f"{MEMORY_RECALL_HEADER}\n{notes}"


_TRIVIAL_ACK_WORDS: Final = frozenset(
    {
        "ok",
        "okay",
        "k",
        "kk",
        "thanks",
        "thank you",
        "thx",
        "ty",
        "yes",
        "yep",
        "yeah",
        "no",
        "nope",
        "cool",
        "nice",
        "got it",
        "sounds good",
        "great",
        "awesome",
        "sure",
        "lol",
        "haha",
        "bye",
        "gm",
        "gn",
    }
)
_GAIA_PRODUCT_QUERY_RE: Final = re.compile(
    r"\b(?:gaia|heygaia|experience company|founder|founders|team|built you|created you|"
    r"who made|open[- ]?source|github|privacy|encrypt|security|train on|billing|plan|pro|"
    r"free|cost|refund|subscription|upgrade|pricing|connect|integration|mcp|"
    r"whatsapp|telegram|imessage|discord|slack|desktop|browser|live view|shortcut|voice|"
    r"workflow|reminder|todo|memory|skill|self[- ]?host|account|delete\s+\w*\s*account|"
    r"notification|inbox desk|brief|roadmap|different from|website|community|"
    r"what can you|how do you|can you)\b",
    re.IGNORECASE,
)
_TASK_FILES_SEGMENT_RE: Final = re.compile(
    r"\s*\|\s*files:\s*/workspace/gaia-tasks/[^|\n]*?(?=\s*\||$)"
)


_LIVE_MEMORIES_HINT_TTL_SECONDS: Final = 30.0
_LIVE_MEMORIES_HINT_MAX: Final = 4_096
#: Short-TTL process hint mirroring user_has_live_memories for non-blocking turn prep.
_live_memories_hint: dict[str, tuple[float, bool]] = {}


def note_user_live_memories(user_id: str, has_memories: bool) -> None:
    """Record a short-TTL process hint of whether user_id currently has live memories."""
    now = monotonic()
    if len(_live_memories_hint) >= _LIVE_MEMORIES_HINT_MAX:
        for stale in [
            uid
            for uid, (ts, _) in _live_memories_hint.items()
            if now - ts > _LIVE_MEMORIES_HINT_TTL_SECONDS
        ]:
            del _live_memories_hint[stale]
        if len(_live_memories_hint) >= _LIVE_MEMORIES_HINT_MAX:
            _live_memories_hint.pop(next(iter(_live_memories_hint)), None)
    _live_memories_hint[user_id] = (now, has_memories)


def clear_user_live_memories_hint(user_id: str) -> None:
    """Drop the in-process live-memories hint for user_id after ingestion."""
    _live_memories_hint.pop(user_id, None)


def cached_user_has_live_memories_hint(user_id: str) -> bool | None:
    """Return the fresh in-process live-memories hint for user_id, or None when unknown/expired."""
    entry = _live_memories_hint.get(user_id)
    if entry is None:
        return None
    ts, has_memories = entry
    if monotonic() - ts > _LIVE_MEMORIES_HINT_TTL_SECONDS:
        _live_memories_hint.pop(user_id, None)
        return None
    return has_memories


def is_trivial_ack(query: str) -> bool:
    """Return whether query is a bare acknowledgement/emoji carrying no retrieval signal."""
    normalized = query.strip().lower().strip(".,!?~ ")
    if not normalized:
        return True
    if normalized in _TRIVIAL_ACK_WORDS:
        return True
    return len(normalized) <= 4 and all(not ch.isalnum() for ch in normalized)


_is_trivial_ack = is_trivial_ack


def needs_gaia_knowledge(request: str) -> bool:
    """Return whether request passes the GAIA product-knowledge pre-filter."""
    if not request or is_trivial_ack(request):
        return False
    return not request.isascii() or bool(_GAIA_PRODUCT_QUERY_RE.search(request))


async def build_fast_recall_block(ctx: SectionContext) -> str:
    """Comms memories from the fast lane, dated.

    Its section's budget is the explicit trade: the reply never waits on memory,
    and search_memory still reaches every memory the lane missed.
    """
    if not (ctx.user_id and ctx.query) or is_trivial_ack(ctx.query):
        return ""
    try:
        has_live = await fast_recall.user_has_live_memories(ctx.user_id)
        note_user_live_memories(ctx.user_id, has_live)
        if not has_live:
            log.set_ns("memory_fast_recall", count=0)
            return ""
        entries = await fast_recall.fast_recall(
            ctx.user_id, ctx.query, conversation_id=ctx.conversation_id
        )
    except Exception:
        # The section contract: one failing source costs only its own section.
        # The logger stamps the handled exception's type and message.
        log.error("Memory fast lane failed", user_id=ctx.user_id)
        return ""
    # Its time is the section's own context_assemble_seconds{stage="section:..."}.
    log.set_ns("memory_fast_recall", count=len(entries))
    if not entries:
        return ""
    lines: list[str] = []
    for entry in entries:
        note = entry_to_note(entry)
        if len(note) > PROMPT_MEMORY_NOTE_MAX_CHARS:
            note = note[: PROMPT_MEMORY_NOTE_MAX_CHARS - 1].rstrip() + "…"
        lines.append(f"- {note}")
    notes = "\n".join(lines)
    return f"{MEMORY_RECALL_HEADER}\n{notes}"


async def build_said_before_block(ctx: SectionContext) -> str:
    """Render what the user said in past chats that bears on this request, dated.

    A worker reads it too: the brief it is handed often leaves out what the user likes or owns.
    """
    request = ctx.request_query or ctx.query
    if not (ctx.user_id and request) or _is_trivial_ack(request):
        return ""
    is_comms = ctx.tier is AgentTier.COMMS
    limit = COMMS_SAID_BEFORE if is_comms else EXECUTOR_SAID_BEFORE
    min_sim = COMMS_SAID_BEFORE_MIN_SIMILARITY if is_comms else EXECUTOR_SAID_BEFORE_MIN_SIMILARITY
    excerpt_chars = COMMS_SAID_BEFORE_MAX_CHARS if is_comms else EXECUTOR_SAID_BEFORE_MAX_CHARS
    try:
        said = await retrieval.said_before(
            ctx.user_id,
            request,
            conversation_id=ctx.conversation_id,
            limit=limit,
            min_similarity=min_sim,
        )
    except Exception:
        # The section contract: one failing source costs only its own section.
        log.error("Past chats lookup failed", user_id=ctx.user_id)
        return ""
    log.set_ns("said_before", count=len(said))
    if not said:
        return ""
    words = "\n".join(
        f"- ({passage.chat[1]:%Y-%m-%d} {passage.time:%H:%M}) {passage.excerpt(excerpt_chars)}"
        for passage in sorted(
            said, key=lambda passage: (passage.chat[1], passage.time, passage.seq)
        )
    )
    return f"{SAID_BEFORE_HEADER}\n{words}"


async def build_gaia_knowledge_block(ctx: SectionContext) -> str:
    request = ctx.request_query or ctx.query
    # Bypass the English keyword gate for non-ASCII queries so non-English product questions still search.
    if not request or not needs_gaia_knowledge(request):
        return ""
    try:
        results = await search_knowledge(request, limit=5)
    except Exception as e:
        log.warning("Error retrieving GAIA knowledge", error=str(e), error_type=type(e).__name__)
        return ""
    if not results:
        return ""
    log.info("Added knowledge items to context", results_count=len(results))
    lines = "\n".join(f"- {content}" for content in results)
    return f"{GAIA_KNOWLEDGE_HEADER}\n{lines}"


async def build_tracked_todos_block(ctx: SectionContext) -> str:
    """Active tracked-todo summary, with this run's bound todo pinned.

    Rendered from the list the repository caches under the user's generation, so
    it is never staler than the last write. The pin is applied here because it is
    per-run binding; a user-keyed cache of the pinned form would leak across turns.
    """
    if not ctx.user_id:
        return ""
    try:
        summary = await tracked_todo_service.get_active_tracked_summary(
            ctx.user_id, active_todo_id=ctx.active_todo_id
        )
        if ctx.tier is AgentTier.COMMS and summary:
            summary = _TASK_FILES_SEGMENT_RE.sub("", summary)
        return summary
    except Exception as e:
        log.warning(
            "Error retrieving tracked todos",
            error=str(e),
            error_type=type(e).__name__,
            user_id=ctx.user_id,
        )
        return ""


#: How many of the user's own conversations still count as "we just met". The
#: live one is included in the count, so 3 covers a first session plus two
#: returns; past that there is real history to lead from and the playbooks stop.
NEW_USER_CONVERSATION_LIMIT = 3


def _selected_needs(preferences: OnboardingPreferencesRecord) -> list[OnboardingNeed]:
    """Return the onboarding needs off a raw preferences bag, in the order picked.

    A value this build does not know (an older client, a renamed need) is
    skipped rather than dropping the whole block.
    """
    raw_needs = preferences.get("needs")
    if not isinstance(raw_needs, list):
        return []
    selected: list[OnboardingNeed] = []
    for raw in raw_needs:
        try:
            selected.append(OnboardingNeed(raw))
        except ValueError:
            log.warning("Unknown onboarding need in preferences", need=str(raw))
    return selected


async def _welcome_chips(ctx: SectionContext) -> tuple[str, ...]:
    """Return the jobs the welcome thread offered, when this turn is in that thread."""
    onboarding = ctx.onboarding
    if not (
        ctx.user_id
        and onboarding
        and onboarding.preferences
        and ctx.conversation_id
        and ctx.conversation_id == onboarding.getting_started_conversation_id
    ):
        return ()
    try:
        return tuple(await seeded_chips(ctx.user_id, onboarding.preferences))
    except Exception as e:
        log.warning(
            "Error reading the welcome chips for new-user guidance",
            error=str(e),
            error_type=type(e).__name__,
            user_id=ctx.user_id,
        )
        return ()


def _mail_facts(onboarding: OnboardingSubdocument | None) -> tuple[str | None, str | None]:
    """(inbox summary, sent-mail portrait) once the Gmail pipeline has finished, else Nones."""
    if onboarding is None or onboarding.bio_status is not BioStatus.COMPLETED:
        return None, None
    summary = PersistedTriageSummary.model_validate(onboarding.triage_summary or {}).summary
    return summary or None, onboarding.user_bio.strip() or None


async def build_new_user_guidance_block(ctx: SectionContext) -> str:
    """Per-need guidance while the user is still new, then one line of what they came for.

    The needs check runs BEFORE the conversation count, so users who predate
    the persona questions never pay for the lookup at all.
    """
    if not (ctx.user_id and ctx.user_preferences):
        return ""
    preferences: OnboardingPreferencesRecord = cast(
        OnboardingPreferencesRecord, ctx.user_preferences
    )
    needs = _selected_needs(preferences)
    other_need = preferences.get("other_need")
    if not isinstance(other_need, str):
        other_need = None
    if not needs and not other_need:
        return ""
    try:
        conversations = await conversation_repository.count_non_onboarding(ctx.user_id)
    except Exception as e:
        log.warning(
            "Error counting conversations for new-user guidance",
            error=str(e),
            error_type=type(e).__name__,
            user_id=ctx.user_id,
        )
        return ""
    if conversations > NEW_USER_CONVERSATION_LIMIT:
        return build_signup_background(needs, other_need)
    profession = preferences.get("profession")
    inbox_summary, mail_portrait = _mail_facts(ctx.onboarding)
    return build_new_user_guidance(
        NewUserFacts(
            profession=str(profession) if profession else "",
            needs=needs,
            other_need=other_need,
            seeded_chips=await _welcome_chips(ctx),
            inbox_summary=inbox_summary,
            mail_portrait=mail_portrait,
        )
    )


async def build_background_banner(ctx: SectionContext) -> str:
    return BACKGROUND_EXECUTION_BANNER if ctx.execution_mode == "background" else ""


async def build_workspace_session_banner(ctx: SectionContext) -> str:
    """State the agent's own session directory and the public artifact URL base.

    The agent never otherwise learns its session id, so a weak model
    fabricates one, writing outside the session the artifact watcher scans.
    The URL line lets it link/embed an artifact at all.
    """
    # Only ``vfs_session_id`` is trusted. Falling back to ``thread_id`` would
    # state ``/workspace/sessions/executor_<conv>/``, sending deliverables
    # outside the directory the artifact watcher scans, where they are lost.
    if not ctx.vfs_session_id:
        return ""
    return (
        f"Session directory: {session_dir(ctx.vfs_session_id)}\n"
        f"Public artifact URL: a file at `artifacts/<name>` is served at "
        f"{FILE_LINKS.artifact_base(ctx.vfs_session_id)}/<name>"
    )


def format_active_todo_banner(todo: TodoDocument) -> str:
    """Return the banner that binds a run to todo and names the files it writes to."""
    folder = f"/workspace/gaia-tasks/{folder_name(todo.id, todo.title)}"
    files = f"{folder}/canvas.md, {folder}/activity.md"
    if todo.observations_content:
        files += f", {folder}/observations.md"
    return (
        "🎯 ACTIVE TODO (this run is bound to this todo)\n"
        f"   id: {todo.id}\n"
        f"   title: {todo.title or 'Untitled'}\n"
        f"   files: {files}\n"
        "\n"
        "   Default write target for this turn: this todo's files.\n"
        "   - Read canvas.md first. Its Standing rules are the user's instructions for this "
        "todo: obey every one over your own defaults.\n"
        "   - Record progress and outcomes as a dated entry at the end "
        "of activity.md; keep Current State in canvas.md true; learnings go in canvas.md.\n"
        "   - Use `add_memory(...)` ONLY for durable cross-cutting facts unrelated to this "
        "todo (rare).\n"
        "   - To work on a different todo, you must reference it explicitly by id."
    )


async def build_todo_guide_block(ctx: SectionContext) -> str:
    """Return tracked-todo instructions when the run is bound to an active_todo_id."""
    if not ctx.active_todo_id:
        return ""
    return TODO_SYSTEM_PROMPT


async def build_active_todo_banner(ctx: SectionContext) -> str:
    if not (ctx.user_id and ctx.active_todo_id):
        return ""
    try:
        doc = await todo_repository.get(ctx.active_todo_id, user_id=ctx.user_id)
    except Exception as e:
        log.warning("active_todo_banner_fetch_failed", error=str(e))
        return ""
    return format_active_todo_banner(doc) if doc else ""


def _dedupe_by_provider(items: list[ConnectedIntegration]) -> list[ConnectedIntegration]:
    """One row per provider, keeping whichever row resolved to a display name.

    A connected set can hold two ids for the same account (a legacy
    google_calendar beside today's googlecalendar) — rendering both once gave
    the agent two activation targets, one resolving to no integration.
    """
    by_provider: dict[str, ConnectedIntegration] = {}
    for item in items:
        key = re.sub(r"[^a-z0-9]", "", item["id"].lower())
        held: ConnectedIntegration | None = by_provider.get(key)
        if held is None or (held["name"] == held["id"] and item["name"] != item["id"]):
            by_provider[key] = item
    return list(by_provider.values())


def _builtin_overlap_lines(items: list[ConnectedIntegration]) -> list[str]:
    """Rows spelling out the built-ins a connected provider would otherwise mask."""
    names = {item["id"]: item["name"] for item in items}
    lines: list[str] = []
    for overlap in BUILTIN_CAPABILITY_OVERLAPS:
        rivals = [names[pid] for pid in sorted(overlap.provider_ids) if pid in names]
        if rivals:
            lines.append(
                BUILTIN_OVERLAP_LINE.format(
                    description=overlap.description,
                    providers=" or ".join(rivals),
                    subagent_id=overlap.subagent_id,
                )
            )
    return lines


async def build_connected_integrations_manifest(
    user_id: str, header: str, account_guidance: str
) -> str:
    """One line per connected integration, so the agent knows what it can reach.

    The parenthesised id is the integration_id for activate_integration; a
    builtin shadowed by a connected provider gets its own row above the rest.
    account_guidance follows the rows whenever an integration lists its accounts.
    """
    try:
        named, accounts = await asyncio.gather(
            get_connected_integrations_named(user_id), _account_rows(user_id)
        )
    except Exception as e:
        log.warning(
            "Error building connected-integrations manifest",
            error=str(e),
            error_type=type(e).__name__,
            user_id=user_id,
        )
        return ""
    if not named:
        return ""
    connected: list[ConnectedIntegration] = _dedupe_by_provider(named)
    rows = await asyncio.gather(*(_manifest_row(item, accounts) for item in connected))
    lines = [header, *_builtin_overlap_lines(connected), *rows]
    if accounts:
        lines.append(account_guidance)
    return "\n".join(lines)


async def _manifest_row(item: ConnectedIntegration, accounts: dict[str, str]) -> str:
    """One manifest line: the integration, its accounts on record, and what it can do."""
    iid, name = item["id"], item["name"]
    row = f"- {name} ({iid})" if name and name != iid else f"- {iid}"
    return f"{row}{accounts.get(iid, '')}{await _what_it_does(iid)}"


async def _account_rows(user_id: str) -> dict[str, str]:
    """' [accounts: a (primary), b]' per integration with connected accounts on record."""
    try:
        records = await list_account_records(user_id)
    except Exception as e:
        log.warning(
            "Could not list integration accounts; manifest rows omit them",
            user_id=user_id,
            error=str(e),
            error_type=type(e).__name__,
        )
        return {}
    return {
        record.integration_id: " [accounts: "
        + ", ".join(describe_account(a, record.primary_account_id) for a in record.accounts)
        + "]"
        for record in records
    }


#: How many tool names the row of an app we wrote no description of shows. Enough for the
#: model to see what it is for ("create issue, list pull requests, ..."), few enough that
#: ten connected integrations stay a screen, not a catalogue.
MANIFEST_TOOL_SAMPLE_SIZE = 5


async def _what_it_does(integration_id: str) -> str:
    """Return ": " and what a connected integration can do: what we wrote about it, else a tool sample.

    Never how many tools: the registry grows when a run activates the integration, and a changed
    count moved every later request of the conversation off its cached prefix. A listing failure
    keeps the bare row, since the connection is real.
    """
    integration = get_integration_by_id(integration_id)
    # A toolkit an admin or a user added carries its provider's own text, which may be empty.
    is_ours = integration is not None and integration.origin == "code"
    if is_ours and integration.subagent_config is not None:
        return f": {integration.subagent_config.capabilities}"
    try:
        tools = await get_integration_tool_list(integration_id)
    except Exception as e:
        log.warning(
            "Could not list tools for a connected integration; manifest row stays bare",
            integration_id=integration_id,
            error=str(e),
            error_type=type(e).__name__,
        )
        return ""
    if not tools:
        return ""
    sample = ", ".join(
        humanize_tool_name(tool.name, integration_id).lower()
        for tool in tools[:MANIFEST_TOOL_SAMPLE_SIZE]
    )
    return f": e.g. {sample}"


async def build_connected_devices_manifest(user_id: str, header: str) -> str:
    """One line per paired device and the servers it exposes.

    Lets the agent route local-file work to the user's own machine instead of the
    cloud sandbox; live status and tool schemas come from list_devices at call time.
    Reads the per-user device manifest, cached for a day and cleared on every
    structural device/server write.
    """
    try:
        entries = await get_device_manifest(user_id)
    except Exception as e:
        log.warning(
            "Error building connected-devices manifest",
            error=str(e),
            error_type=type(e).__name__,
            user_id=user_id,
        )
        return ""
    if not entries:
        return ""
    lines = [header]
    for entry in entries:
        names = ", ".join(entry.servers)
        exposing = f" exposing: {names}" if names else ""
        # Include the id verbatim: it is the device_id run_on_device / the device
        # tools take. Without it the model invents one from the name and the call
        # fails the ownership check.
        lines.append(f"- {entry.name} ({entry.platform}, id: {entry.id}){exposing}")
    return "\n".join(lines)


async def build_mascot_look_block(ctx: SectionContext) -> str:
    """Return the name and look the user gave their GAIA, or "" when they have not met it."""
    if not ctx.user_id:
        return ""
    try:
        mascot = await get_mascot(ctx.user_id)
    except Exception as e:
        log.warning(
            "Error building mascot look",
            error=str(e),
            error_type=type(e).__name__,
            user_id=ctx.user_id,
        )
        return ""
    if mascot is None:
        return ""
    worn = (
        mascot.headwear,
        mascot.eyewear,
        mascot.earwear,
        mascot.neckwear,
        mascot.companion,
        mascot.gag,
    )
    lines: list[str] = []
    if mascot.name != MASCOT_DEFAULT_NAME:
        lines.append(MASCOT_NAME_LINE.format(name=mascot.name))
    if mascot.skin is not MascotSkin.GAIA:
        lines.append(MASCOT_SHELL_LINE.format(skin=_look_words(mascot.skin)))
    if mascot.accessory_count:
        items = ", ".join(_look_words(item) for item in worn if item is not None)
        lines.append(MASCOT_WORN_LINE.format(worn=items))
    return " ".join([*lines, MASCOT_LOOK_NOTE]) if lines else ""


def _look_words(item: StrEnum) -> str:
    return item.value.replace("-", " ")


async def build_provider_metadata_block(integration_id: str, user_id: str) -> str:
    """Who the user is on this provider, for activate_integration: one account's identity, or the list of several."""
    integration = get_integration_by_id(integration_id)
    if not integration:
        return ""
    try:
        record = await get_account_record(user_id, integration_id)
    except Exception as e:
        log.warning(
            f"{LogTag.AGENT} Failed to read the integration's accounts",
            integration_id=integration_id,
            user_id=user_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        return ""
    if record is None or not record.accounts:
        return ""
    title = integration.name.upper()
    if len(record.accounts) == 1:
        identity = record.accounts[0].identity
        if not identity:
            return ""
        lines = "\n".join(f"- {key}: {value}" for key, value in identity.items())
        return f"USER CONTEXT FOR {title}:\n{lines}"
    lines = "\n".join(
        f"- {describe_account(a, record.primary_account_id)}" for a in record.accounts
    )
    return f"USER'S {title} ACCOUNTS:\n{lines}\n{MULTI_ACCOUNT_INSTRUCTION}"


async def build_open_items_block(ctx: SectionContext) -> str:
    """List what waits on the user in this conversation (open_items.py), oldest first, and how this tier acts on it.

    Without this a turn never sees what past turns left undecided: comms could not read
    "1 yes 2 no" against it, and a worker could not withdraw a step no longer needed. A failed
    read is logged as an error and the turn goes on without it. Capped to keep a hoarding
    conversation out of the cache prefix.
    """
    if not ctx.conversation_id or not ctx.user_id:
        return ""
    try:
        items = await open_items(ctx.user_id, ctx.conversation_id)
    except Exception as e:
        log.error(
            "open_items_fetch_failed",
            error_type=type(e).__name__,
            error=str(e),
            conversation_id=ctx.conversation_id,
        )
        return ""
    if not items:
        return ""
    shown = items[:OPEN_ITEMS_SHOWN]
    lines = [
        f"- {'' if item.number is None else f'[{item.number}] '}id={item.id} | {item.kind} | "
        f"asked {_pending_age(item.created_at)} | {_anchors(item)}{item.summary}"
        for item in shown
    ]
    if len(items) > len(shown):
        lines.append(f"(+{len(items) - len(shown)} more open)")
    lines.append(OPEN_ITEMS_ANSWER_LINE if ctx.tier is AgentTier.COMMS else OPEN_ITEMS_REVOKE_LINE)
    return OPEN_ITEMS_HEADER + "\n" + "\n".join(lines)


def _anchors(item: OpenItem) -> str:
    """Return what an answer to the item is checked against: the name it is about, and the answers it offered."""
    about = f"about {' / '.join(item.names)} | " if item.names else ""
    offers = f"offers {' / '.join(item.choices)} | " if item.choices else ""
    return about + offers


def _pending_age(created_at: datetime | None) -> str:
    """Coarse age bucket for an open item; unknown when the timestamp is absent.

    Bucketed to the day so the open-items block stays byte-stable inside
    the cache-stable context slot (per-minute ages would bust the prompt-cache
    prefix every minute while a pending sits open).
    """
    if created_at is None:
        return "?"
    delta = datetime.now(UTC) - created_at
    if delta.days > 0:
        return f"{delta.days}d"
    return "today"
