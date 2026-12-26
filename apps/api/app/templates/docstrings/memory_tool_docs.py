"""Docstrings for memory-related tools; each argument is described once, on the argument itself."""

ADD_MEMORY = """Store a durable long-term memory the user explicitly asked to remember (auto-deduped/filed; pass `folder` only if named). Not for one-off context or tasks (use todo tools)."""

SEARCH_MEMORY = """Semantic search over user memories (optional `folder`, `since`, `until`). Returns IDs (for `update_memory`), folders, dates, scores."""

UPDATE_MEMORY = """Correct an existing memory by ID (from `search_memory`); chains a new version, archiving the old. Returns new version ID and folder."""

FORGET_MEMORY = """Forget something across notes, past chats, and journal. Always call this when asked to forget (never claim it's gone/never kept without calling). Use `update_memory` to correct facts."""

SEARCH_JOURNAL = """Search day-by-day episodic journal (optional `since`/`until`). Returns matching entries/summaries with dates. Use `get_journal` for one date."""

GET_JOURNAL = (
    """Read journal entries and summary for one date (`YYYY-MM-DD`; omit for local today)."""
)

READ_MEMORY_DOCUMENT = """Read a core memory doc: 'user', 'memory', 'agenda' (already injected each turn), or 'people' (relationship register)."""

UPDATE_MEMORY_DOCUMENT = """Full-replace a core memory doc (read first and carry over everything still true). Use only when asked or clearly wrong (auto-maintained in background). Returns new version number."""
