"""A browser run's missing field is answered from the user's memory before the user is asked."""

from unittest.mock import AsyncMock, patch

import pytest

from app.constants.browser import (
    BROWSER_DONE_REQUIRED_EMPTY,
    BROWSER_MISSING_VALUE_ALREADY_ASKED,
    BROWSER_MISSING_VALUE_RECALL_LIMIT,
    BROWSER_MISSING_VALUE_RECALLED,
    BROWSER_REQUIRED_FIELDS_ASK,
    HandoffMode,
    SensitiveCategory,
)
from app.models.memory_models import MemoryEntry, MemorySearchResult
from app.schemas.browser import HandoffRequest
from app.services.browser.missing_value import MissingValueLookup

pytestmark = pytest.mark.unit

FIELD = "LinkedIn/Twitter/X/GitHub URL"
REASON = "Enter your profile URL. After that I'll go to the next page."
PROFILE = "Aryan's GitHub is github.com/aryanranderiya"


class _Asked:
    def __init__(self) -> None:
        self.calls: list[tuple[str, SensitiveCategory]] = []

    async def __call__(self, ask: HandoffRequest) -> str:
        # Every ask here is a question the user answers in chat.
        assert ask.mode is HandoffMode.REPLY
        self.calls.append((ask.reason, ask.category))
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


def _knowing(found: dict[str, list[str]]) -> AsyncMock:
    """Memory recall that confidently knows the fields in found, with their memories."""

    async def _recalled(user_id: str, field: str, *, limit: int) -> MemorySearchResult:
        memories = [MemoryEntry(content=text) for text in found.get(field, [])]
        return MemorySearchResult(
            memories=memories, total_count=len(memories), has_confident_match=bool(memories)
        )

    return AsyncMock(side_effect=_recalled)


async def test_a_done_hears_which_fields_are_empty_memorys_values_and_the_users_ask() -> None:
    asked = _Asked()
    recall = _knowing({"Phone": ["Phone is +91 98765 43210", "Work phone is +91 22 1234"]})

    with patch("app.services.browser.missing_value.memory_engine.recall", recall):
        told = await MissingValueLookup("user-1", asked).fill_required(["Phone", "City"])

    assert told == "\n".join(
        [
            BROWSER_DONE_REQUIRED_EMPTY.format(fields="Phone, City"),
            BROWSER_MISSING_VALUE_RECALLED.format(
                field="Phone",
                memories="- Phone is +91 98765 43210\n- Work phone is +91 22 1234",
            ),
            "asked the user",
        ]
    )
    assert asked.calls == [
        (BROWSER_REQUIRED_FIELDS_ASK.format(fields="City"), SensitiveCategory.NONE)
    ]
    assert {call.kwargs["limit"] for call in recall.await_args_list} == {
        BROWSER_MISSING_VALUE_RECALL_LIMIT
    }


async def test_a_field_the_agent_already_asked_the_user_for_lets_the_done_stand() -> None:
    asked = _Asked()

    with patch("app.services.browser.missing_value.memory_engine.recall", _knowing({})):
        lookup = MissingValueLookup("user-1", asked)
        await lookup(REASON, FIELD)
        told = await lookup.fill_required([FIELD])

    assert told is None
    assert asked.calls == [(REASON, SensitiveCategory.NONE)]


async def test_a_field_the_user_was_already_asked_for_is_not_asked_again() -> None:
    asked = _Asked()

    with patch("app.services.browser.missing_value.memory_engine.recall", _knowing({})):
        lookup = MissingValueLookup("user-1", asked)
        await lookup(REASON, FIELD)
        again = await lookup(REASON, FIELD)

    assert again == BROWSER_MISSING_VALUE_ALREADY_ASKED.format(field=FIELD)
    assert asked.calls == [(REASON, SensitiveCategory.NONE)]
