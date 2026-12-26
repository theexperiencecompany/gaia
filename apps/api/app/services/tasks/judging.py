"""What the user meant by their own words, read by the small judge before GAIA acts on them."""

import asyncio
from collections.abc import Mapping

from app.constants.hil import HIL_JEV_TIMEOUT_SECONDS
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
