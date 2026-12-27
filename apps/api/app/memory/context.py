"""Hot-path core context — the memory injected into every system prompt.

get_core_context is a single Redis hit on the steady state (plan F1,
sub-5ms budget). On a miss it assembles the user's core documents plus
today's and yesterday's journal lines from Postgres and re-caches. Every
ingestion (and any core-document write) invalidates the key, so the TTL is
only a backstop.
"""

import asyncio
from datetime import date as date_type, timedelta

from app.constants.memory import (
    CORE_CONTEXT_CACHE_KEY,
    CORE_CONTEXT_CACHE_TTL,
    CORE_CONTEXT_SECTION_MAX_CHARS,
    CORE_CONTEXT_TRUNC_MARKER,
    RECENT_ACTIVITY_ENTRY_CAP,
    RECENT_ACTIVITY_ENTRY_MAX_CHARS,
    MemoryDocType,
)
from app.db.redis import delete_cache, get_cache, set_cache
from app.db.tables.memory import MemoryEpisode
from app.memory import pg_store
from app.memory.retrieval import invalidate_recall_cache
from app.memory.user_time import local_today
from shared.py.wide_events import log

# Public: message_helpers re-splits the joined string on these headings to
# separate the volatile agenda/journal from the cacheable documents.
AGENDA_HEADING = "## Current agenda"
RECENT_ACTIVITY_HEADING = "## Recent activity"
ABOUT_USER_HEADING = "## About the user"

_DOC_SECTIONS: list[tuple[MemoryDocType, str]] = [
    (MemoryDocType.USER_MD, ABOUT_USER_HEADING),
    (MemoryDocType.MEMORY_MD, "## Assistant conventions"),
    (MemoryDocType.AGENDA_MD, AGENDA_HEADING),
]


def _strip_leading_h1(content: str) -> str:
    """Drop a leading '# Title' line, so get_core_context's own heading is the top H1/H2 marker.

    Lines not starting with a single '#' followed by a space are left alone.
    """
    first_newline = content.find("\n")
    first_line = content[:first_newline] if first_newline != -1 else content
    rest = content[first_newline + 1 :] if first_newline != -1 else ""
    if first_line.startswith("# ") and not first_line.startswith("## "):
        return rest.lstrip("\n")
    return content


def _bounded(body: str, doc_type: MemoryDocType) -> str:
    """Clip one document to its own share of the always-injected block.

    Bounded per-document rather than head/tail-cutting the joined block,
    since a single cut over everything let an oversized section eat the one
    after it. The write path caps these too; this is the read-side backstop.
    """
    limit = CORE_CONTEXT_SECTION_MAX_CHARS.get(doc_type)
    if limit is None or len(body) <= limit:
        return body
    log.warning(
        "memory_core_context_section_clipped",
        error_type="core_context_section_over_budget",
        doc_type=doc_type.value,
        chars=len(body),
        limit=limit,
    )
    return body[:limit] + CORE_CONTEXT_TRUNC_MARKER


async def get_core_context(user_id: str) -> str:
    """Assembled always-injected memory context, cached in Redis.

    Empty documents and empty journal days are omitted; a user with no
    memory at all gets "".
    """
    cache_key = CORE_CONTEXT_CACHE_KEY.format(user_id=user_id)
    cached = await get_cache(cache_key)
    if isinstance(cached, str):
        return cached

    # "Today"/"Yesterday" follow the user's wall clock, not UTC's.
    today = await local_today(user_id)
    documents, episodes = await asyncio.gather(
        pg_store.get_documents(user_id),
        pg_store.get_episodes_range(user_id, today - timedelta(days=1), today),
    )

    documents_by_type = {document.doc_type: document for document in documents}
    sections: list[str] = []
    for doc_type, heading in _DOC_SECTIONS:
        document = documents_by_type.get(doc_type.value)
        if document is not None and document.content.strip():
            body = _bounded(_strip_leading_h1(document.content.strip()), doc_type)
            sections.append(f"{heading}\n{body}")

    recent_activity = _format_recent_activity(episodes, today)
    if recent_activity:
        sections.append(f"{RECENT_ACTIVITY_HEADING}\n{recent_activity}")

    context = "\n\n".join(sections)
    await set_cache(cache_key, context, ttl=CORE_CONTEXT_CACHE_TTL)
    return context


def about_the_user(core_context: str) -> str:
    """Return the About-the-user section of an assembled core context, or "" when it has none."""
    if not core_context.startswith(f"{ABOUT_USER_HEADING}\n"):
        return ""
    body = core_context[len(ABOUT_USER_HEADING) + 1 :]
    # user.md has headings of its own (work, places, routines), so only a known section ends it.
    later = [heading for _, heading in _DOC_SECTIONS if heading != ABOUT_USER_HEADING]
    for heading in (*later, RECENT_ACTIVITY_HEADING):
        body = body.partition(f"\n\n{heading}\n")[0]
    return body.strip()


async def invalidate_core_context(user_id: str) -> None:
    """Drop the cached core context (call after ingestion or document writes)."""
    await delete_cache(CORE_CONTEXT_CACHE_KEY.format(user_id=user_id))


async def invalidate_user_memory_caches(user_id: str) -> None:
    """Drop everything memory-cached for a user: recall results + core context.

    The single invalidation point every memory mutation (ingestion, edits,
    forgets, wipes) goes through.
    """
    await invalidate_recall_cache(user_id)
    await invalidate_core_context(user_id)


def _format_recent_activity(episodes: list[MemoryEpisode], today: date_type) -> str:
    """Compact journal rendering, bounded so it never dumps a whole day.

    A past day collapses to its rollover summary; today emits only its NEWEST
    entries, with a static (not numbered) note when older ones are dropped, so
    emitted bytes stay stable between additions for prompt-cache hit rate.
    """
    blocks: list[str] = []
    for episode in episodes:
        label = "Today" if episode.date == today else "Yesterday"
        if episode.date != today and episode.summary:
            blocks.append(f"### {label} ({episode.date.isoformat()})\n{episode.summary.strip()}")
            continue
        if not episode.entries:
            continue
        # Emit the NEWEST entries (last RECENT_ACTIVITY_ENTRY_CAP), not an anchored-at-start
        # window, and no numbered counter — the omitted-note is byte-identical across turns.
        cap = RECENT_ACTIVITY_ENTRY_CAP
        recent = episode.entries[-cap:] if len(episode.entries) > cap else episode.entries
        lines = []
        for line in recent:
            text = line.text.strip()
            if len(text) > RECENT_ACTIVITY_ENTRY_MAX_CHARS:
                text = text[: RECENT_ACTIVITY_ENTRY_MAX_CHARS - 1].rstrip() + "…"
            lines.append(f"- {line.time} {text}".rstrip())
        if len(episode.entries) > cap:
            lines.append("- (earlier entries omitted)")
        blocks.append(f"### {label} ({episode.date.isoformat()})\n" + "\n".join(lines))
    return "\n".join(blocks)
