"""What the user meant by their own words, read by the small judge before GAIA acts on them."""

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from app.constants.hil import (
    ASKS_BACK_CRITERIA,
    ASKS_BACK_INSTRUCTIONS,
    ASKS_BACK_LINE,
    ASKS_BACK_QUESTION_KEY,
    HIL_JEV_JUDGE_MODEL_NAME,
    HIL_JEV_MODEL_NAME,
    HIL_JEV_TIMEOUT_SECONDS,
    ONLY_ASKS_CRITERIA,
    ONLY_ASKS_INSTRUCTIONS,
    ONLY_ASKS_LINE,
    ONLY_ASKS_QUESTION_KEY,
    SETS_LIMIT_CRITERIA,
    SETS_LIMIT_INSTRUCTIONS,
    SETS_LIMIT_LINE,
    SETS_LIMIT_QUESTION_KEY,
)
from app.constants.llm_ledger import ASKS_BACK_LABEL, ONLY_ASKS_LABEL, SETS_LIMIT_LABEL
from app.services.hil.jev_client import post_decisions
from shared.py.wide_events import log


@dataclass(frozen=True, slots=True)
class WordsQuestion:
    """A yes-or-no question about the user's words, and the model its line was measured on."""

    key: str
    instructions: str
    criteria: Mapping[str, str]
    #: What the call is booked under.
    label: str
    model: str = HIL_JEV_MODEL_NAME


_ASKS_BACK: Final = WordsQuestion(
    ASKS_BACK_QUESTION_KEY, ASKS_BACK_INSTRUCTIONS, ASKS_BACK_CRITERIA, ASKS_BACK_LABEL
)
_ONLY_ASKS: Final = WordsQuestion(
    ONLY_ASKS_QUESTION_KEY, ONLY_ASKS_INSTRUCTIONS, ONLY_ASKS_CRITERIA, ONLY_ASKS_LABEL
)
_SETS_LIMIT: Final = WordsQuestion(
    SETS_LIMIT_QUESTION_KEY,
    SETS_LIMIT_INSTRUCTIONS,
    SETS_LIMIT_CRITERIA,
    SETS_LIMIT_LABEL,
    model=HIL_JEV_JUDGE_MODEL_NAME,
)


async def how_likely(
    question: WordsQuestion, facts: Mapping[str, object], *, user_id: str
) -> float | None:
    """Return how likely the words mean what is asked of them, from 0 to 1; None when nobody could read them."""
    try:
        async with asyncio.timeout(HIL_JEV_TIMEOUT_SECONDS):
            body = await post_decisions(
                dict(facts),
                {
                    question.key: {
                        "type": "noul",
                        "instructions": question.instructions,
                        "criteria": dict(question.criteria),
                    }
                },
                label=question.label,
                user_id=user_id,
                model=question.model,
            )
        likely = body.noul(question.key)
    except Exception as e:  # the caller has a safe way to go on with words nobody read
        log.warning(
            "task_words.unread",
            asked=question.key,
            error=str(e)[:300],
            error_type=type(e).__name__,
        )
        return None
    log.set(task_words={question.key: likely})
    return likely


async def asks_back(user_id: str, asked: str, choices: Sequence[str], words: str) -> bool:
    """Whether the user wants to know something before they answer what GAIA asked; words nobody could read do not."""
    likely = await how_likely(
        _ASKS_BACK,
        {"gaia_asked": asked, "choices": list(choices), "user_wrote": words},
        user_id=user_id,
    )
    return likely is not None and likely >= ASKS_BACK_LINE


async def only_asks(user_id: str, asked: str, words: str) -> bool:
    """Whether the user only wants to know something about what GAIA has ready; words nobody could read do not."""
    likely = await how_likely(
        _ONLY_ASKS,
        {"gaia_asked": asked, "user_wrote": words},
        user_id=user_id,
    )
    return likely is not None and likely >= ONLY_ASKS_LINE


async def sets_limit(user_id: str, words: str, amount: str) -> bool:
    """Whether the user's own words make this very amount the most something may cost; words nobody could read do not."""
    likely = await how_likely(
        _SETS_LIMIT,
        {"user_wrote": words, "amount": amount},
        user_id=user_id,
    )
    return likely is not None and likely >= SETS_LIMIT_LINE
