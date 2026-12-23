"""Docstrings for deep research tools."""

DEEP_RESEARCH = """
Research a topic across many sources: parallel searches, then the full text of the best pages.

ONLY for a researched deliverable (a synthesis over many sources, a structured comparison, a
market or technical report) or an explicit deep-research ask. It is slow and expensive: a quick
fact is web_search_tool, one known page is fetch_webpages.

Returns sources with their content, the sub_queries it ran, and source_count.
- Every URL you give must come from `sources`, copied as it stands. NEVER invent or rebuild a
  URL, title, author, date or statistic.
- Say so when a source has fetch_error or is marked "[Snippet only: full page unavailable]", and
  when source_count is 0 say you found nothing: never fill the gap.
- Say what was searched and which pages could not be read.
- Cite inline as [1], [2] with a numbered reference list at the end, at a length that fits depth.
"""

RESEARCH_INSTRUCTIONS = (
    "You have full page content from multiple research sources. "
    "CRITICAL (ANTI-HALLUCINATION): Only cite and reference URLs that appear in the `sources` list "
    "returned by this tool. NEVER invent, guess, or fabricate URLs, titles, authors, or statistics. "
    "If a source failed to fetch (has fetch_error) or contains only a snippet, note this limitation "
    "clearly rather than making up the missing content. "
    "If source_count is 0 or no results were found, state that clearly: do not hallucinate results. "
    "TRANSPARENCY: Mention what searches were run (sub_queries) and how many sources were found and "
    "fetched successfully. "
    "Match response depth to the requested research depth (quick, standard, deep). "
    "The user explicitly requested deep research, so they expect depth and completeness, not a short overview. "
    "Cover every important aspect thoroughly: explain concepts in detail, include specific data points, "
    "statistics, examples, quotes, technical details, and nuances from the sources. "
    "Structure the response with clear headings and subheadings. Each section should be substantive: "
    "multiple paragraphs, not a single sentence. "
    "Reproduce key data, numbers, and specific findings directly from the sources rather than vaguely referencing them. "
    "Highlight agreements and contradictions across sources. "
    "Always cite with [1], [2] notation inline and include a full numbered reference list at the end "
    "using only the URLs from the `sources` list. "
    "Use length appropriate to the selected depth and topic complexity."
)
