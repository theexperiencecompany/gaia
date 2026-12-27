"""What the user meant by their own words, read by the small judge before GAIA acts on them."""

import asyncio
from collections.abc import Mapping, Sequence

from app.constants.hil import (
    ASKS_BACK_CRITERIA,
    ASKS_BACK_INSTRUCTIONS,
    ASKS_BACK_LINE,
    ASKS_BACK_QUESTION_KEY,
    HIL_JEV_TIMEOUT_SECONDS,
    ONLY_ASKS_CRITERIA,
    ONLY_ASKS_INSTRUCTIONS,
    ONLY_ASKS_LINE,
    ONLY_ASKS_QUESTION_KEY,
)
from app.constants.llm_ledger import ASKS_BACK_LABEL, ONLY_ASKS_LABEL
from app.services.hil.jev_client import post_decisions
from shared.py.wide_events import log


async def how_likely(
    key: str,
    instructions: str,
    criteria: Mapping[str, str],
    facts: Mapping[str, object],
    *,
    label: str,
    user_id: str,
) -> float | None:
    """Return how likely the words mean what is asked of them, from 0 to 1; None when nobody could read them."""
    try:
        async with asyncio.timeout(HIL_JEV_TIMEOUT_SECONDS):
            body = await post_decisions(
                dict(facts),
                {
                    key: {
                        "type": "noul",
                        "instructions": instructions,
                        "criteria": dict(criteria),
                    }
                },
                label=label,
                user_id=user_id,
            )
        likely = body.noul(key)
    except Exception as e:  # the caller has a safe way to go on with words nobody read
        log.warning("task_words.unread", asked=key, error=str(e)[:300], error_type=type(e).__name__)
        return None
    log.set(task_words={key: likely})
    return likely


async def asks_back(user_id: str, asked: str, choices: Sequence[str], words: str) -> bool:
    """Whether the user wants to know something before they answer what GAIA asked; words nobody could read do not."""
    likely = await how_likely(
        ASKS_BACK_QUESTION_KEY,
        ASKS_BACK_INSTRUCTIONS,
        ASKS_BACK_CRITERIA,
        {"gaia_asked": asked, "choices": list(choices), "user_wrote": words},
        label=ASKS_BACK_LABEL,
        user_id=user_id,
    )
    return likely is not None and likely >= ASKS_BACK_LINE


async def only_asks(user_id: str, asked: str, words: str) -> bool:
    """Whether the user only wants to know something about what GAIA has ready; words nobody could read do not."""
    likely = await how_likely(
        ONLY_ASKS_QUESTION_KEY,
        ONLY_ASKS_INSTRUCTIONS,
        ONLY_ASKS_CRITERIA,
        {"gaia_asked": asked, "user_wrote": words},
        label=ONLY_ASKS_LABEL,
        user_id=user_id,
    )
    return likely is not None and likely >= ONLY_ASKS_LINE
