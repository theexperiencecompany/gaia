"""A bot user's late yes or no to approvals that closed before they answered them in chat."""

from collections.abc import Sequence
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.constants.chat import ConversationSource
from app.models.conversation_log_models import Entry, UserMessage
from app.services.conversation.closed_approvals import answers_closed_approvals
from tests.unit.services.conversation.log_helpers import asked, logged, user
from tests.unit.services.conversation.runtime_doubles import CONVERSATION, USER


def _on_telegram(text: str) -> UserMessage:
    return UserMessage(id="late", text=text, surface=ConversationSource.TELEGRAM)


async def _answers(before: Sequence[Entry], reply: UserMessage) -> bool:
    entries = [logged(seq, entry) for seq, entry in enumerate([*before, reply], start=1)]
    log = MagicMock()
    log.read_after = AsyncMock(return_value=entries)
    return await answers_closed_approvals(log, CONVERSATION, USER, entries[-1])


async def test_a_late_yes_to_an_approval_asked_since_the_user_spoke_answers_it() -> None:
    assert await _answers([user("u1"), asked("a1", "t1", "ap1")], _on_telegram("yes"))


@pytest.mark.parametrize("text", ["hello there", "yes 1"])
async def test_a_message_that_is_not_a_reply_to_those_approvals_is_left_alone(text: str) -> None:
    assert not await _answers([user("u1"), asked("a1", "t1", "ap1")], _on_telegram(text))


async def test_a_numbered_reply_names_the_approval_it_answers() -> None:
    numbered = asked("a1", "t1", "ap1").model_copy(update={"number": 2})

    assert await _answers([user("u1"), numbered], _on_telegram("yes 2"))


async def test_an_approval_the_user_has_spoken_since_is_no_longer_what_a_yes_answers() -> None:
    assert not await _answers([asked("a1", "t1", "ap1"), user("u1")], _on_telegram("yes"))


async def test_a_web_message_is_never_read_as_a_bot_reply() -> None:
    web = UserMessage(id="late", text="yes", surface=ConversationSource.WEB)

    assert not await _answers([user("u1"), asked("a1", "t1", "ap1")], web)


async def test_the_approvals_are_read_from_the_users_own_conversation() -> None:
    entries = [logged(1, asked("a1", "t1", "ap1")), logged(2, _on_telegram("yes"))]
    log = MagicMock()
    log.read_after = AsyncMock(return_value=entries)

    await answers_closed_approvals(log, CONVERSATION, USER, entries[-1])

    log.read_after.assert_awaited_once_with(CONVERSATION, USER, 0)
