"""A browser run's missing field is answered from the user's memory before the user is asked."""

from unittest.mock import AsyncMock, patch

import pytest

from app.constants.browser import SensitiveCategory
from app.models.memory_models import MemoryEntry, MemorySearchResult
from app.services.browser.missing_value import MissingValueLookup

pytestmark = pytest.mark.unit

FIELD = "LinkedIn/Twitter/X/GitHub URL"
REASON = "Enter your profile URL. After that I'll go to the next page."
PROFILE = "Aryan's GitHub is github.com/aryanranderiya"


class _Asked:
    def __init__(self) -> None:
        self.calls: list[tuple[str, SensitiveCategory]] = []

    async def __call__(self, reason: str, category: SensitiveCategory) -> str:
        self.calls.append((reason, category))
        return "asked the user"


def _recall(*, confident: bool) -> AsyncMock:
    found = MemorySearchResult(
        memories=[MemoryEntry(content=PROFILE)], total_count=1, has_confident_match=confident
    )
    return AsyncMock(return_value=found)


async def test_a_field_the_memory_answers_never_reaches_the_user() -> None:
    asked = _Asked()
    recall = _recall(confident=True)

    with patch("app.services.browser.missing_value.memory_engine.recall", recall):
        answer = await MissingValueLookup("user-1", asked)(REASON, FIELD)

    assert asked.calls == []
    assert PROFILE in answer
    assert recall.await_args.args == ("user-1", FIELD)


async def test_a_field_the_memory_does_not_answer_goes_to_the_user() -> None:
    asked = _Asked()

    with patch("app.services.browser.missing_value.memory_engine.recall", _recall(confident=False)):
        answer = await MissingValueLookup("user-1", asked)(REASON, FIELD)

    assert answer == "asked the user"
    assert asked.calls == [(REASON, SensitiveCategory.NONE)]


async def test_a_field_asked_again_after_its_lookup_goes_to_the_user() -> None:
    asked = _Asked()
    recall = _recall(confident=True)
    lookup = MissingValueLookup("user-1", asked)

    with patch("app.services.browser.missing_value.memory_engine.recall", recall):
        await lookup(REASON, FIELD)
        await lookup(REASON, f" {FIELD.upper()} ")

    assert recall.await_count == 1
    assert asked.calls == [(REASON, SensitiveCategory.NONE)]


async def test_a_run_for_no_user_asks_without_a_lookup() -> None:
    asked = _Asked()
    recall = _recall(confident=True)

    with patch("app.services.browser.missing_value.memory_engine.recall", recall):
        await MissingValueLookup(None, asked)(REASON, FIELD)

    recall.assert_not_awaited()
    assert asked.calls == [(REASON, SensitiveCategory.NONE)]


async def test_a_failed_lookup_fails_loud() -> None:
    asked = _Asked()

    with (
        patch(
            "app.services.browser.missing_value.memory_engine.recall",
            AsyncMock(side_effect=RuntimeError("memory down")),
        ),
        pytest.raises(RuntimeError),
    ):
        await MissingValueLookup("user-1", asked)(REASON, FIELD)
