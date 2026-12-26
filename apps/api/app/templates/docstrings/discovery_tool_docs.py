"""Docstrings for the comms-tier discovery tools.

Retrieval matches on these, so each one leads with the user phrasings that
should reach it rather than with a description of the implementation.
"""

SEARCH_PUBLIC_WORKFLOWS = """
WORKFLOWS (SEARCH PUBLIC TEMPLATES): find ready-made public workflow templates.

Use this tool when the user asks:
- "Any public workflow for a weekly investor update?"
- "Is there a ready-made workflow for X?"
- "Do you have a template for daily standup notes?"
- "What workflows can I start from?"
- "Any prebuilt automation for my inbox?"

PARAMETERS:
- `query` (str): the outcome the user wants ("weekly investor update",
  "morning briefing", "triage my inbox").

BEHAVIOR:
- Searches the featured (explore) and community public workflow templates by
  title, description and the integration they are built around.

RETURN VALUE:
`{"workflows": [...], "query": ..., "explore_url": ...}` with up to 5 rows:
- title: the template name
- description: one line on what it does
- source_integration: the integration it is built around, or null
- slug: its handle on the explore page, or null

IMPORTANT: there is NO in-chat action that adds a public workflow. The user
adds it themselves on the explore page, so give them `explore_url` and never
claim you added, created or activated the template. If a row's
`source_integration` is not connected, hand the connect to the executor
(call_executor: connect it).
"""
