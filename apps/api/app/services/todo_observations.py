"""observations.md: the evidence a task keeps for the patterns it learned.

Under each "## " section, one block per pattern: a "### <pattern>" line, then
"- <key>: <value>" lines (conclusion, confidence, first seen, last seen, daily
counts, earlier). Conclusions change as the evidence under them accumulates.
"""

from app.constants.task_work import (
    OBSERVATION_CONCLUSION,
    OBSERVATION_CONFIDENCE,
    OBSERVATIONS_PROMPT_MAX_CHARS,
)
from app.services.canvas_markdown import HTML_COMMENT_RE

_CONCLUSION_PREFIXES = (f"- {OBSERVATION_CONCLUSION}:", f"- {OBSERVATION_CONFIDENCE}:")


def bounded_observations(observations: str) -> str:
    """Return observations.md for a prompt: whole when it fits, else its headings and conclusions."""
    if len(observations) <= OBSERVATIONS_PROMPT_MAX_CHARS:
        return observations
    note = (
        f"[only the conclusions of {len(observations)} characters; read observations.md "
        "before you write it]"
    )
    kept = [
        line
        for line in HTML_COMMENT_RE.sub("", observations).splitlines()
        if line.startswith(("#", *_CONCLUSION_PREFIXES))
    ]
    conclusions = "\n".join(kept)
    room = OBSERVATIONS_PROMPT_MAX_CHARS - len(note) - 1
    if len(conclusions) > room:
        conclusions = conclusions[:room].rpartition("\n")[0]
    return f"{note}\n{conclusions}"
