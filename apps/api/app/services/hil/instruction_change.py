"""What a standing-instructions save changes, for the intent judge.

update_user_instructions carries the FULL new text, so the judge would weigh the
user's untouched earlier instructions as content "the user did not ask for" in
this turn. It judges only the lines the save adds or removes.
"""

import difflib

from app.models.user_instructions_models import GLOBAL_INSTRUCTIONS_SCOPE
from app.services.user_instructions_service import get_instructions_record


def _lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


async def judged_instruction_args(user_id: str, args: dict[str, object]) -> dict[str, object]:
    """Swap the full replacement text for its added and removed lines against the stored text."""
    scope = args.get("scope", GLOBAL_INSTRUCTIONS_SCOPE)
    content = args.get("content")
    if not isinstance(scope, str) or not isinstance(content, str):
        return args
    current = (await get_instructions_record(user_id, scope)).content
    diff = [
        line
        for line in difflib.ndiff(_lines(current), _lines(content))
        if line.startswith(("+ ", "- "))
    ]
    return {
        "scope": scope,
        "content_change": {
            "added": [line[2:] for line in diff if line.startswith("+ ")],
            "removed": [line[2:] for line in diff if line.startswith("- ")],
        },
    }
