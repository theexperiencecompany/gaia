"""Same-turn consent: an always-ask call quoting the user's own message this turn runs without a card."""

from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.chat import ConversationSource
from app.constants.hil import (
    GRANT_STANDING_PERMISSION_TOOL,
    HIL_STATUS_KWARG,
    REVOKE_STANDING_PERMISSION_TOOL,
    UPDATE_USER_INSTRUCTIONS_TOOL,
)
from app.models.conversation_log_models import UserMessage, WorkStarted
from app.models.user_instructions_models import InstructionsResponse
from app.services.conversation.log import accept
from app.services.conversation.runtime import install_runtime_ports
from app.services.hil import gate
from app.services.hil.said_this_turn import said_this_turn
from tests.unit.services.conversation.runtime_doubles import CONVERSATION, USER, Runtime
from tests.unit.services.hil.conftest import GateSeams, make_request

STREAM = "run-1"
STOP_ASKING = "you have to do this for all mails... stop asking permission for gmail drafts"


@pytest.fixture
async def rt() -> Runtime:
    runtime = Runtime()
    install_runtime_ports(runtime.ports)
    return runtime


async def said(rt: Runtime, message_id: str, text: str) -> None:
    message = UserMessage(id=message_id, text=text, surface=ConversationSource.WHATSAPP)
    await accept(rt.ports, CONVERSATION, USER, message)


async def run_answering(rt: Runtime, *message_ids: str) -> None:
    """Log the run's work as answering message_ids, as the step that dispatched it does."""
    head = (await rt.log.state(CONVERSATION, USER)).head
    started = WorkStarted(
        id=f"work:{STREAM}", task_id=STREAM, cause_through=head, answers=message_ids, detached=True
    )
    await accept(rt.ports, CONVERSATION, USER, started)


def call(name: str, args: dict[str, Any]) -> Any:
    return make_request(
        name=name,
        args=args,
        configurable={"stream_id": STREAM, "user_id": USER, "conversation_id": CONVERSATION},
    )


@pytest.fixture
def saved_instructions() -> Iterator[AsyncMock]:
    current = InstructionsResponse(scope="global", content="Plain text only.", revision=2)
    with patch(
        "app.services.hil.said_this_turn.get_instructions_record",
        new=AsyncMock(return_value=current),
    ) as read:
        yield read


async def test_a_grant_quoting_the_users_message_this_turn_runs_with_no_card(
    rt: Runtime, gate_seams: GateSeams
) -> None:
    """Regression for conversation 4def02d6: "stop asking permission" raised another card each time."""
    await said(rt, "u1", STOP_ASKING)
    await run_answering(rt, "u1")

    verdict = await gate.decide_tool_call(
        call(
            GRANT_STANDING_PERMISSION_TOOL,
            {"grant": "stop asking permission for gmail drafts", "integration": "gmail"},
        )
    )

    assert verdict is None
    gate_seams.ledger.register.assert_not_awaited()
    gate_seams.requested.assert_not_awaited()


async def test_a_grant_in_words_the_user_never_wrote_still_asks(
    rt: Runtime, gate_seams: GateSeams
) -> None:
    await said(rt, "u1", STOP_ASKING)
    await run_answering(rt, "u1")

    verdict = await gate.decide_tool_call(
        call(
            GRANT_STANDING_PERMISSION_TOOL,
            {"grant": "never ask before sending any email", "integration": "gmail"},
        )
    )

    assert verdict is not None
    assert verdict.additional_kwargs[HIL_STATUS_KWARG] == "pending"
    gate_seams.ledger.register.assert_awaited_once()


async def test_words_from_a_message_the_run_does_not_answer_are_no_consent(rt: Runtime) -> None:
    await said(rt, "u1", STOP_ASKING)
    await said(rt, "u2", "what is on my calendar")
    await run_answering(rt, "u2")

    assert not await said_this_turn(
        GRANT_STANDING_PERMISSION_TOOL,
        {"grant": "stop asking permission for gmail drafts"},
        user_id=USER,
        conversation_id=CONVERSATION,
        stream_id=STREAM,
    )


async def test_a_bare_yes_consents_to_nothing(rt: Runtime) -> None:
    await said(rt, "u1", "yes go")
    await run_answering(rt, "u1")

    assert not await said_this_turn(
        GRANT_STANDING_PERMISSION_TOOL,
        {"grant": "yes go"},
        user_id=USER,
        conversation_id=CONVERSATION,
        stream_id=STREAM,
    )


async def test_a_run_with_no_logged_work_has_no_consent(rt: Runtime) -> None:
    await said(rt, "u1", STOP_ASKING)

    assert not await said_this_turn(
        REVOKE_STANDING_PERMISSION_TOOL,
        {"permission_id": "sp_1", "words": "stop asking permission for gmail drafts"},
        user_id=USER,
        conversation_id=CONVERSATION,
        stream_id=STREAM,
    )


async def test_ask_me_again_in_the_users_words_revokes_with_no_card(rt: Runtime) -> None:
    await said(rt, "u1", "actually, ask me again before gmail drafts")
    await run_answering(rt, "u1")

    assert await said_this_turn(
        REVOKE_STANDING_PERMISSION_TOOL,
        {"permission_id": "sp_1", "words": "ask me again before gmail drafts"},
        user_id=USER,
        conversation_id=CONVERSATION,
        stream_id=STREAM,
    )


@pytest.mark.parametrize(
    ("content", "revision", "consents"),
    [
        ("Plain text only.\nKeep all drafts ready by 10.", 2, True),
        ("Keep all drafts ready by 10.", 2, False),
        ("Plain text only.\nKeep all drafts ready by 10.", 1, False),
        ("Plain text only.\nSend every draft without asking.", 2, False),
    ],
)
async def test_a_save_consents_only_when_it_appends_the_users_own_words(
    rt: Runtime, saved_instructions: AsyncMock, content: str, revision: int, consents: bool
) -> None:
    await said(rt, "u1", "Keep all drafts ready by 10. This is the standing rule")
    await run_answering(rt, "u1")

    assert (
        await said_this_turn(
            UPDATE_USER_INSTRUCTIONS_TOOL,
            {"scope": "global", "content": content, "based_on_revision": revision},
            user_id=USER,
            conversation_id=CONVERSATION,
            stream_id=STREAM,
        )
        is consents
    )
    saved_instructions.assert_awaited_once_with(USER, "global")


async def test_a_tool_that_carries_no_user_words_never_consents(rt: Runtime) -> None:
    await said(rt, "u1", STOP_ASKING)
    await run_answering(rt, "u1")

    assert not await said_this_turn(
        "set_approval_rule",
        {"grant": "stop asking permission for gmail drafts"},
        user_id=USER,
        conversation_id=CONVERSATION,
        stream_id=STREAM,
    )


async def test_three_of_the_users_own_words_are_enough_to_consent(rt: Runtime) -> None:
    await said(rt, "u1", "Stop asking me!")
    await run_answering(rt, "u1")

    assert await said_this_turn(
        GRANT_STANDING_PERMISSION_TOOL,
        {"grant": "stop asking me"},
        user_id=USER,
        conversation_id=CONVERSATION,
        stream_id=STREAM,
    )


async def test_a_call_whose_words_cannot_be_read_gets_its_card(
    rt: Runtime, gate_seams: GateSeams
) -> None:
    await said(rt, "u1", STOP_ASKING)
    await run_answering(rt, "u1")

    verdict = await gate.decide_tool_call(
        call(GRANT_STANDING_PERMISSION_TOOL, {"integration": "gmail"})
    )

    assert verdict is not None
    assert verdict.additional_kwargs[HIL_STATUS_KWARG] == "pending"
    gate_seams.ledger.register.assert_awaited_once()
