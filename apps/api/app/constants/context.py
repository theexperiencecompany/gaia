"""Context assembly: how long a turn waits on each section, and how much of its text it keeps."""

#: A section's budget unless it declares its own: a backstop against a hung
#: dependency, not a latency target; tighten from context_assemble_seconds{stage}.
CONTEXT_SECTION_BUDGET_SECONDS = 1.0
#: For what the turn is wrong without: the user's apps, devices, standing instructions and open
#: questions. At 1 s the apps were left out of 57 of 8,656 turns (30 days to 2026-12-24), and
#: a turn without them tells the user GAIA cannot reach their mail.
NEEDED_SECTION_BUDGET_SECONDS = 5.0

#: The longest per-turn section kept whole unless it declares its own length.
CONTEXT_SECTION_MAX_CHARS = 4_000
