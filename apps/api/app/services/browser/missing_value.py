"""Answer a browser run's missing fields from the user's memory before the user is asked.

Each field is looked up once per run, whether the agent asked for it or a done found it
empty: a confident match goes back to the agent as the action's answer; the fields with
none, or a run with no user, go to the user in one takeover.
"""

from app.constants.browser import (
    BROWSER_DONE_REQUIRED_EMPTY,
    BROWSER_MISSING_VALUE_RECALL_LIMIT,
    BROWSER_MISSING_VALUE_RECALLED,
    BROWSER_REQUIRED_FIELDS_ASK,
    SensitiveCategory,
)
from app.memory.engine import memory_engine
from app.services.browser.tools import TakeoverFn
from shared.py.wide_events import log


def _key(field: str) -> str:
    return field.strip().casefold()


class MissingValueLookup:
    """One run's missing-value handler: the user's memory first, the user second."""

    def __init__(self, user_id: str | None, ask_user: TakeoverFn) -> None:
        self._user_id = user_id
        self._ask_user = ask_user
        self._looked_up: set[str] = set()

    async def __call__(self, reason: str, field: str) -> str:
        """Answer the agent's own ask for one field."""
        if _key(field) in self._looked_up:
            return await self._ask_user(reason, SensitiveCategory.NONE)
        recalled = await self._recall(field)
        return recalled or await self._ask_user(reason, SensitiveCategory.NONE)

    async def fill_required(self, fields: list[str]) -> str | None:
        """Answer a done that left these required fields empty; None when every one was already handled."""
        fresh = [field for field in fields if _key(field) not in self._looked_up]
        if not fresh:
            return None
        answers: list[str] = []
        missing: list[str] = []
        for field in fresh:
            recalled = await self._recall(field)
            if recalled:
                answers.append(recalled)
            else:
                missing.append(field)
        if missing:
            ask = BROWSER_REQUIRED_FIELDS_ASK.format(fields=", ".join(missing))
            answers.append(await self._ask_user(ask, SensitiveCategory.NONE))
        return "\n".join([BROWSER_DONE_REQUIRED_EMPTY.format(fields=", ".join(fresh)), *answers])

    async def _recall(self, field: str) -> str | None:
        """Mark the field looked up; return what the user's memory confidently holds about it."""
        self._looked_up.add(_key(field))
        if self._user_id is None:
            return None
        found = await memory_engine.recall(
            self._user_id, field, limit=BROWSER_MISSING_VALUE_RECALL_LIMIT
        )
        log.set_ns("browser", missing_value_recalled=found.has_confident_match)
        if not found.has_confident_match:
            return None
        memories = "\n".join(f"- {memory.content}" for memory in found.memories)
        return BROWSER_MISSING_VALUE_RECALLED.format(field=field, memories=memories)
