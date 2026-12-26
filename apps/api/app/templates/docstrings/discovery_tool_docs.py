"""Docstrings for the comms-tier discovery tools.

Retrieval matches on these, so each one leads with the user phrasings that
should reach it rather than with a description of the implementation.
"""

SEARCH_PUBLIC_WORKFLOWS = """Search ready-made public workflow templates by desired outcome `query`.
Returns `{"workflows": [...], "query", "explore_url"}` (up to 5: `title`, `description`, `source_integration`, `slug`).
No in-chat add action: give the user `explore_url` and never claim you added/activated it. Delegate unconnected `source_integration` via `call_executor`."""
