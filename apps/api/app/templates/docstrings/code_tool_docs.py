"""Docstring for the tool that reads GAIA's own code."""

READ_OWN_CODE = """
Read GAIA's own code, as released: the functions a question is about, whole, with what calls them and
what they call.

Use it to explain WHY after the timeline showed WHAT: what a rule really is, when something is skipped,
what an error means. Never start here: code says what can happen, only the timeline says what did.
Read the gaia-investigate skill first.

Ask with names (record_undelivered, WorkflowRow, reminder_tasks.py) or the exact words of an error. A plain
question finds little: turn it into names, and follow the names you find in the answer.

This is for your understanding. Tell the user what it means in plain words, never code, file names or
function names.
"""
