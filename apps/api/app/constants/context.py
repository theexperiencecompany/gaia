"""Context assembly: how long a turn waits on each section, and how much of its text it keeps."""

#: A section's budget unless it declares its own: a backstop against a hung
#: dependency, not a latency target; tighten from context_assemble_seconds{stage}.
CONTEXT_SECTION_BUDGET_SECONDS = 1.0

#: The longest per-turn section kept whole unless it declares its own length.
CONTEXT_SECTION_MAX_CHARS = 4_000
