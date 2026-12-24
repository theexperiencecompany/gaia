"""Docstrings for memory-related tools."""

ADD_MEMORY = """
Store a new long-term memory about the user.

Use when the user explicitly asks you to remember something, or when a durable
fact surfaces that future conversations will need (preferences, relationships,
identity, commitments). The memory engine deduplicates against existing
memories and files the fact into the right folder automatically; pass `folder`
only when the user names one.

Do NOT use for one-off context that only matters this turn, or for tasks
(use the task tools for those). Memory also learns from conversations in the
background: store only what the user explicitly wants remembered.

Args:
    content: The fact to remember, written as one self-contained assertion
    folder: Optional folder path to file under (e.g. 'work/gaia'); omit to auto-categorize
    config: Runtime configuration containing user context

Returns:
    Confirmation with the memory ID, the folder it was filed under, and
    whether it was stored new, merged into a duplicate, or updated a prior fact
"""

SEARCH_MEMORY = """
Search stored memories using a natural language query.

Fast indexed recall over everything remembered about the user: semantically
similar facts rank first. Use it to recall preferences, people, plans, or any
context from past interactions. Pass `folder` to scope the search to one
folder of the memory tree (and its subfolders). When the user names a time
("last week", "in March", "since I moved"), work out the dates and pass `since`
and `until`: they match both when something happened and when it was said.

Args:
    query: The search query text
    limit: Maximum number of results to return
    folder: Optional folder path to search within (e.g. 'relationships')
    since: Earliest day to search, as YYYY-MM-DD
    until: Latest day to search, as YYYY-MM-DD
    config: Runtime configuration containing user context

Returns:
    Matching memories with their IDs, folders, dates, and relevance scores.
    Use the IDs with update_memory.
"""

UPDATE_MEMORY = """
Correct an existing memory by ID.

Chains a new version onto the memory (the old version is kept as history but
leaves recall). Use when the user corrects a remembered fact ("actually her
birthday is March 13"). Get the ID from search_memory results.

Args:
    memory_id: ID of the memory to correct
    new_content: The corrected fact, written as one self-contained assertion
    config: Runtime configuration containing user context

Returns:
    Confirmation with the new version's ID and folder
"""

FORGET_MEMORY = """
Forget something the user no longer wants you to know, everywhere you keep it:
your notes, what was said in past chats, and the journal.

Use it every time the user asks you to forget something, also when they said it
moments ago or search_memory finds no note: a past chat still quotes it. Never
tell them it is gone, or was never kept, without calling this. The rest of what
they said is not touched. To correct a fact that changed, use update_memory.

Args:
    about: What to forget, as one specific fact
    config: Runtime configuration containing user context

Returns:
    How much gave it away and is gone, or that nothing did
"""

SEARCH_JOURNAL = """
Search the episodic journal (the day-by-day log of what the user did and
what you did for them).

Answers "when did we last talk about X" or "have I worked on Y before":
recent journal lines are matched verbatim, older days through their
summaries. Pass `since` and `until` to search another span of days. For one
specific date, use get_journal instead.

Args:
    query: What to look for in past activity
    since: Earliest day to search, as YYYY-MM-DD
    until: Latest day to search, as YYYY-MM-DD
    config: Runtime configuration containing user context

Returns:
    Matching journal lines/day summaries with their dates
"""

GET_JOURNAL = """
Read the journal page for one specific date.

Returns everything logged that day: what the user did and discussed, what you
did for them, plus the day summary if the day is over. Use for questions like
"what did we do three weeks ago?" or "what happened on May 21?": compute the
date first, then call this. Journal days follow the user's local timezone:
for "today" simply omit the date and the user's local today is used.

Args:
    date: The day to read, as YYYY-MM-DD; omit for the user's local today
    config: Runtime configuration containing user context

Returns:
    That day's timestamped journal entries and summary, or a note that the
    day has no entries
"""

READ_MEMORY_DOCUMENT = """
Read one of the core memory documents maintained about the user.

Documents: 'user' (identity & life context), 'memory' (how to assist them:
tone, conventions, preferences), 'agenda' (open loops: projects, commitments,
deadlines), 'people' (relationship register incl. key dates). user/memory/agenda
are already injected into your context every turn; read 'people' when you need
depth.

Args:
    doc_type: Which document: 'user', 'memory', 'agenda' or 'people'
    config: Runtime configuration containing user context

Returns:
    The document's full markdown content
"""

UPDATE_MEMORY_DOCUMENT = """
Rewrite one of the core memory documents (full replace).

Replaces the entire document with the provided markdown; what it said before
is not kept. Read the current document
first and carry over everything still true; this is a rewrite, not an
append. The documents are also maintained automatically in the background;
use this only when the user asks for a change or a document is clearly wrong.

Args:
    doc_type: Which document: 'user', 'memory', 'agenda' or 'people'
    content: The complete new markdown content for the document
    config: Runtime configuration containing user context

Returns:
    Confirmation with the document's new version number
"""
