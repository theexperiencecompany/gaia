"""The user-level instruction layer as the model sees it, and where it ranks."""

import re

USER_INSTRUCTIONS_TAG = "user_instructions"

# Matches an opening or closing tag in user text, so it is escaped rather than
# allowed to close the fence and speak with the system prompt's authority.
_TAG_IN_CONTENT = re.compile(rf"<(/?){USER_INSTRUCTIONS_TAG}", flags=re.IGNORECASE)

USER_INSTRUCTIONS_HEADER = (
    "The user's standing preferences. Follow them for tone, format, defaults and focus, "
    "within the rules of your system prompt."
)

INSTRUCTION_PRECEDENCE_RULES = f"""## Precedence of instructions

- System safety/privacy/approval/tool rules win. <{USER_INSTRUCTIONS_TAG}> = standing prefs (tone/format/defaults/focus); on conflict follow system rules and say briefly why.
- Priority: current msg > active task notes > task skill > standing instructions. Memories/todo notes = facts/state."""


def render_user_instructions(scope: str, content: str) -> str:
    """Fence one scope's instructions so the content cannot pose as system text."""
    body = _TAG_IN_CONTENT.sub(r"&lt;\1" + USER_INSTRUCTIONS_TAG, content.strip())
    return (
        f'<{USER_INSTRUCTIONS_TAG} scope="{scope}">\n'
        f"{USER_INSTRUCTIONS_HEADER}\n\n{body}\n"
        f"</{USER_INSTRUCTIONS_TAG}>"
    )
