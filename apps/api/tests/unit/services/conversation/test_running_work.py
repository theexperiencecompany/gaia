"""running_elsewhere: the work a user has going in their other chats, named the way they would tell it apart."""

from unittest.mock import AsyncMock, patch

import pytest

from app.constants.chat import ConversationSource
from app.constants.conversation import RUNNING_WORK_NAME_CHARS
from app.db.repositories.conversation_sweep import RunningHead
from app.db.repositories.conversations import Head
from app.models.conversation_log_models import Entry, UserMessage
from app.models.conversation_models import ConversationDocument
from app.services.conversation.running_work import RunningWork, running_elsewhere
from tests.unit.services.conversation.log_helpers import (
    asked,
    at,
    decided,
    fired,
    fold,
    logged,
    started,
    todo_woke,
    user,
)

pytestmark = pytest.mark.unit

USER = "user-1"
REPOSITORY = "app.services.conversation.running_work.conversation_sweep_repository"


def _running(
    *entries: Entry, source: ConversationSource = ConversationSource.WEB, cause: int = 1
) -> RunningHead:
    state, _ = fold(entries)
    document = ConversationDocument(
        conversation_id="c-other", user_id=USER, description="Trip planning", source=source
    )
    return RunningHead(
        Head(document=document, log_head=len(entries), state=state),
        logged(cause, entries[cause - 1]),
    )


async def _listed(running: RunningHead) -> RunningWork:
    with patch(f"{REPOSITORY}.list_running_of", AsyncMock(return_value=[running])) as listing:
        [work] = await running_elsewhere(USER, "c-here")
    listing.assert_awaited_once_with(USER, besides="c-here")
    return work


@pytest.mark.parametrize(
    ("running", "name"),
    [
        (_running(fired("f")), 'workflow "Morning brief"'),
        (_running(todo_woke("t"), started("w", "t1", 1)), 'to-do "Watch the Acme thread"'),
        (_running(user("u1")), '"text of u1" in the chat "Trip planning"'),
        (
            _running(user("u1"), source=ConversationSource.IMESSAGE),
            '"text of u1" in their iMessage chat',
        ),
        # A decision carried it on, so no message of theirs names it.
        (
            _running(user("u1"), decided("d", "ap1"), started("w", "t1", 2), cause=2),
            'work in the chat "Trip planning"',
        ),
        # A message of files alone has no words to go by.
        (
            _running(UserMessage(id="u1", text=" ", surface=ConversationSource.WEB)),
            'work in the chat "Trip planning"',
        ),
    ],
    ids=["workflow", "to-do", "chat", "bot-chat", "continued", "no-words"],
)
async def test_work_is_named_by_what_started_it(running: RunningHead, name: str) -> None:
    assert (await _listed(running)).name == name


async def test_a_long_message_is_named_on_one_short_line() -> None:
    message = UserMessage(id="u1", text="find\n\nflights " * 40, surface=ConversationSource.WEB)

    name = (await _listed(_running(message))).name

    said = ("find flights " * 40)[:RUNNING_WORK_NAME_CHARS]
    assert name.startswith(f'"{said}')
    assert len(name) < RUNNING_WORK_NAME_CHARS + 40


async def test_work_carries_the_id_and_start_of_its_cause() -> None:
    work = await _listed(_running(fired("f"), started("w", "t1", 1)))

    assert (work.id, work.conversation_id, work.started_at) == ("f", "c-other", at(1))
    assert not work.awaits_approval


async def test_work_waiting_on_an_approval_says_so() -> None:
    running = _running(fired("f"), started("w", "t1", 1), asked("a", "t1", "ap1"))

    assert (await _listed(running)).awaits_approval
