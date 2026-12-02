"""Answer a browser run's missing field from the user's memory before the user is asked.

Each field is looked up once per run: a confident match goes back to the agent as
the action's answer; no match, a second ask for the field, or a run with no user
hands the step to the user as any other takeover.
"""

from app.constants.browser import (
    BROWSER_MISSING_VALUE_RECALL_LIMIT,
    BROWSER_MISSING_VALUE_RECALLED,
    SensitiveCategory,
)
from app.memory.engine import memory_engine
from app.services.browser.tools import TakeoverFn
from shared.py.wide_events import log


class MissingValueLookup:
    """One run's missing-value handler: the user's memory first, the user second."""

    def __init__(self, user_id: str | None, ask_user: TakeoverFn) -> None:
        self._user_id = user_id
        self._ask_user = ask_user
        self._looked_up: set[str] = set()

    async def __call__(self, reason: str, field: str) -> str:
        key = field.strip().casefold()
        if self._user_id is None or key in self._looked_up:
            return await self._ask_user(reason, SensitiveCategory.NONE)
        self._looked_up.add(key)
        found = await memory_engine.recall(
            self._user_id, field, limit=BROWSER_MISSING_VALUE_RECALL_LIMIT
        )
        log.set_ns("browser", missing_value_recalled=found.has_confident_match)
        if not found.has_confident_match:
            return await self._ask_user(reason, SensitiveCategory.NONE)
        memories = "\n".join(f"- {memory.content}" for memory in found.memories)
        return BROWSER_MISSING_VALUE_RECALLED.format(field=field, memories=memories)
