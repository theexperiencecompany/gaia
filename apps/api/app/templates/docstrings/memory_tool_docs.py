"""Docstrings for memory-related tools; each argument is described once, on the argument itself."""

ADD_MEMORY = "Save a durable user fact (pass folder only if named); not for tasks."

SEARCH_MEMORY = "Search user memories (call when recalling/comparing remembered facts or dates). Returns IDs, folders, dates."

UPDATE_MEMORY = "Correct a memory by ID (from search_memory)."

FORGET_MEMORY = "Forget a fact across notes, chats, and journal (always call on forget requests)."

SEARCH_JOURNAL = """Search day-by-day episodic journal (optional `since`/`until`). Returns matching entries/summaries with dates. Use `get_journal` for one date."""

GET_JOURNAL = (
    """Read journal entries and summary for one date (`YYYY-MM-DD`; omit for local today)."""
)

READ_MEMORY_DOCUMENT = """Read a core memory doc: 'user', 'memory', 'agenda' (already injected each turn), or 'people' (relationship register)."""

UPDATE_MEMORY_DOCUMENT = """Full-replace a core memory doc (read first and carry over everything still true). Use only when asked or clearly wrong (auto-maintained in background). Returns new version number."""
