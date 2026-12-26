"""Docstrings for memory-related tools; each argument is described once, on the argument itself."""

ADD_MEMORY = """Store a durable long-term memory the user explicitly asked to remember (auto-deduped/filed; pass `folder` only if named). Not for one-off context or tasks (use todo tools)."""

SEARCH_MEMORY = """Semantic search over user memories (optional `folder`, `since`, `until`). Returns IDs (for `update_memory`), folders, dates, scores."""

UPDATE_MEMORY = """
Correct an existing memory by ID.

Chains a new version onto the memory (the old version is kept as history but
leaves recall). Use when the user corrects a remembered fact ("actually her
birthday is March 13"). Get the ID from search_memory results.

Returns:
    Confirmation with the new version's ID and folder
"""

FORGET_MEMORY = """Forget something across notes, past chats, and journal. Always call this when asked to forget (never claim it's gone/never kept without calling). Use `update_memory` to correct facts."""

SEARCH_JOURNAL = """Search day-by-day episodic journal (optional `since`/`until`). Returns matching entries/summaries with dates. Use `get_journal` for one date."""

GET_JOURNAL = (
    """Read journal entries and summary for one date (`YYYY-MM-DD`; omit for local today)."""
)

READ_MEMORY_DOCUMENT = """Read a core memory doc: 'user', 'memory', 'agenda' (already injected each turn), or 'people' (relationship register)."""

UPDATE_MEMORY_DOCUMENT = """
Rewrite one of the core memory documents (full replace).

Replaces the entire document with the provided markdown; what it said before
is not kept. Read the current document
first and carry over everything still true; this is a rewrite, not an
append. The documents are also maintained automatically in the background;
use this only when the user asks for a change or a document is clearly wrong.

Returns:
    Confirmation with the document's new version number
"""
