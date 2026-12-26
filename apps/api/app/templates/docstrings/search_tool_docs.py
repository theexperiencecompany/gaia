"""Docstrings for search-related tools."""

WEB_SEARCH_TOOL = """Fast web search returning snippets, titles, and real URLs (for current/public facts; not deep dives, files, or memory).
Rules: NEVER invent URLs, titles, sources, or dates; use only returned URLs; attribute as "found via search"; if empty/failed, say so plainly.
Args: query_text (concise query). Returns JSON with summarized results and verified URLs."""

DEEP_RESEARCH_TOOL = """In-depth multi-page web research (slow/expensive). Use ONLY when the user explicitly asks for a deep dive, full article analysis, or thorough technical docs.
Args: query_text. Returns JSON with full content and summaries."""
