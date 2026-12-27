"""Changing one text the way the user says: what the model is given, and what comes back."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.tasks import TaskAssignee
from app.models.task_models import TaskDocument
from app.schemas.tasks import TaskRewriteRequest
from app.services.checked_call import CheckedCall, Rejected
from app.services.tasks import rewriting
from shared.py.analytics import UserId
from shared.py.analytics.catalog.tasks import TaskAskRewritten

pytestmark = pytest.mark.unit

USER = "6812f0b3c9a14e2b7d5a9b01"
TASK = TaskDocument(
    id="6a86d47d4d42eebf6a5670b3",
    user_id=USER,
    assignee=TaskAssignee.GAIA,
    title="Seed round",
    body="Email the investors",
)
Answer = Callable[[str, CheckedCall], Awaitable[object]]


async def _rewrite(answer: Answer) -> tuple[str | None, str]:
    """Return the text that comes back and the prompt the model was given."""
    prompts: list[str] = []

    async def call(_user: str, prompt: str, checked: CheckedCall) -> object:
        prompts.append(prompt)
        return await answer(prompt, checked)

    with (
        patch.object(rewriting, "checked_structured_call", call),
        patch.object(rewriting, "require_task", AsyncMock(return_value=TASK)),
        patch.object(rewriting, "user_profile", AsyncMock(return_value="Runs a design studio")),
        patch.object(rewriting, "asks_of", AsyncMock(return_value={})),
        patch.object(rewriting, "capture") as captured,
    ):
        text = await rewriting.rewrite(
            USER,
            TASK.id,
            TaskRewriteRequest(text="Hi Rohan, 20 minutes?", change="Mention Berlin", to="Rohan"),
        )
    captured.assert_called_once_with(UserId(USER), TaskAskRewritten())
    return text.text, prompts[0]


async def test_the_model_gets_the_text_as_it_stands_who_it_is_for_and_what_to_change() -> None:
    async def answer(_prompt: str, checked: CheckedCall) -> object:
        return checked.schema(is_change=True, text=" Hi Rohan, 20 minutes in Berlin? \n")

    text, prompt = await _rewrite(answer)
    assert text == "Hi Rohan, 20 minutes in Berlin?"
    for given in ("Hi Rohan, 20 minutes?", "Mention Berlin", "Rohan", "Email the investors"):
        assert given in prompt


async def test_an_empty_text_is_sent_back() -> None:
    async def answer(_prompt: str, checked: CheckedCall) -> object:
        assert isinstance(await checked.check(checked.schema(is_change=True, text="  ")), Rejected)
        return await checked.check(checked.schema(is_change=True, text="Hi"))

    text, _ = await _rewrite(answer)
    assert text == "Hi"


async def test_words_that_are_no_change_to_the_text_are_what_gaia_does_instead() -> None:
    """Regression: "No, he told me he pays Friday" came back as a reworded reminder, one press from going out."""
    request = TaskRewriteRequest(text="Please pay by Friday", change="No, he pays on Friday")

    async def call(_user: str, _prompt: str, checked: CheckedCall) -> object:
        return await checked.check(checked.schema(is_change=False, text=""))

    with (
        patch.object(rewriting, "checked_structured_call", call),
        patch.object(rewriting, "require_task", AsyncMock(return_value=TASK)),
        patch.object(rewriting, "user_profile", AsyncMock(return_value=None)),
        patch.object(rewriting, "asks_of", AsyncMock(return_value={})),
        patch.object(rewriting, "set_aside", AsyncMock()) as set_aside,
        patch.object(rewriting, "capture") as captured,
    ):
        assert (await rewriting.rewrite(USER, TASK.id, request)).text is None
    set_aside.assert_awaited_once_with(USER, TASK, request)
    captured.assert_not_called()


async def test_a_gap_to_fill_in_is_sent_back_unless_it_was_there_before() -> None:
    async def answer(_prompt: str, checked: CheckedCall) -> object:
        gap = checked.schema(is_change=True, text="It comes to [amount].")
        assert isinstance(await checked.check(gap), Rejected)
        link = checked.schema(is_change=True, text="See [the invoice](https://x.co).")
        return await checked.check(link)

    text, _ = await _rewrite(answer)
    assert text == "See [the invoice](https://x.co)."
