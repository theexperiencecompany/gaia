"""Answer a browser run's missing fields from the user's memory before the user is asked.

Each field is looked up in memory once and asked of the user at most once per run: a
confident match goes back to the agent; a field with none, or still empty after one,
goes to the user, a done's fields in one takeover.
"""

from app.constants.browser import (
    BROWSER_DONE_REQUIRED_EMPTY,
    BROWSER_MISSING_VALUE_ALREADY_ASKED,
    BROWSER_MISSING_VALUE_RECALL_LIMIT,
    BROWSER_MISSING_VALUE_RECALLED,
    BROWSER_REQUIRED_FIELDS_ASK,
    HandoffMode,
    SensitiveCategory,
)
from app.memory.engine import memory_engine
from app.schemas.browser import HandoffRequest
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
        self._asked: set[str] = set()

    async def __call__(self, reason: str, field: str) -> str:
        """Answer the agent's own ask for one field."""
        if _key(field) in self._asked:
            return BROWSER_MISSING_VALUE_ALREADY_ASKED.format(field=field)
        recalled = None if _key(field) in self._looked_up else await self._recall(field)
        if recalled:
            return recalled
        self._asked.add(_key(field))
        return await self._ask_user(_question(reason))

    async def fill_required(self, fields: list[str]) -> str | None:
        """Answer a done that left these required fields empty; None once the user was asked for each.

        A field memory answered but the agent left empty goes to the user on the next done.
        """
        open_fields = [field for field in fields if _key(field) not in self._asked]
        if not open_fields:
            return None
        answers: list[str] = []
        missing: list[str] = []
        for field in open_fields:
            recalled = None if _key(field) in self._looked_up else await self._recall(field)
            if recalled:
                answers.append(recalled)
            else:
                missing.append(field)
        log.set_ns(
            "browser",
            required_empty={
                "fields": len(open_fields),
                "hits": len(answers),
                "misses": len(missing),
            },
        )
        if missing:
            self._asked.update(_key(field) for field in missing)
            ask = BROWSER_REQUIRED_FIELDS_ASK.format(fields=", ".join(missing))
            answers.append(await self._ask_user(_question(ask)))
        return "\n".join(
            [BROWSER_DONE_REQUIRED_EMPTY.format(fields=", ".join(open_fields)), *answers]
        )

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


def _question(reason: str) -> HandoffRequest:
    """Ask the user for a value they reply with in chat: nothing to do on the page."""
    return HandoffRequest(category=SensitiveCategory.NONE, mode=HandoffMode.REPLY, reason=reason)
