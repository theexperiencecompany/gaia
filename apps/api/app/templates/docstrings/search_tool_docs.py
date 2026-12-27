"""Docstrings for search-related tools."""

WEB_SEARCH_TOOL = (
    "Fast web search for current/changing public info (news, prices, live dates, docs). "
    "Skip timeless facts or conditional actions. Never invent URLs/titles/dates; if empty/failed, say plainly."
)

DEEP_RESEARCH_TOOL = """In-depth multi-page web research (slow/expensive). Use ONLY when the user explicitly asks for a deep dive, full article analysis, or thorough technical docs.
Args: query_text. Returns JSON with full content and summaries."""
