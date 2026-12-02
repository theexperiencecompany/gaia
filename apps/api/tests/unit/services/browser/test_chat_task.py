"""The browser step a chat's user is asked to finish, read from the turn's own identity, over fakeredis."""

import pytest

from app.constants.browser import BROWSER_HANDOFF_KEY_PREFIX, HandoffDecision
from app.constants.chat import ConversationSource
from app.constants.log_tags import LogTag
from app.db.redis import redis_cache
from app.models.agent_models import AgentConfigurable
from app.schemas.browser import NewHandoff
from app.services.browser.chat_task import (
    ChatTurn,
    PausedStep,
    paused_step,
    user_message_turn,
)
from app.services.browser.handoff import bot_chat_address, create_pending_handoff, resolve_handoff
from tests.helpers import captured_wide_event

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("fake_redis")]

USER = "6812f0b3c9a14e2b7d5a91cc"
WEB_TURN = ChatTurn(conversation_id="conv-1", user_id=USER, source=ConversationSource.WEB)
DM = bot_chat_address(ConversationSource.TELEGRAM, USER)
DM_TURN = ChatTurn(conversation_id="conv-dm", user_id=USER, source=ConversationSource.TELEGRAM)


async def _paused(handoff_id: str, reply_to: str, user_id: str = USER) -> None:
    await create_pending_handoff(
        handoff_id,
        NewHandoff(user_id=user_id, conversation_id="conv-1", reason="Sign in", reply_to=reply_to),
    )


class TestUserMessageTurn:
    def test_a_users_turn_carries_its_chat_and_channel(self) -> None:
        configurable: AgentConfigurable = {
            "thread_id": "conv-dm",
            "user_id": USER,
            "conversation_source": "telegram",
        }

        turn = user_message_turn(configurable)

        assert turn == DM_TURN
        assert turn.reply_address == DM

    def test_a_web_turn_answers_in_its_own_conversation(self) -> None:
        turn = user_message_turn({"thread_id": "conv-1", "user_id": USER})

        assert turn is not None
        assert turn.reply_address == "conv-1"

    @pytest.mark.parametrize(
        "configurable",
        [
            {"thread_id": "conv-1", "user_id": USER, "execution_mode": "background"},
            {"thread_id": "conv-1"},
            {"user_id": USER},
        ],
        ids=["background", "no-user", "no-chat"],
    )
    def test_a_turn_with_no_users_message_behind_it_is_none(
        self, configurable: AgentConfigurable
    ) -> None:
        assert user_message_turn(configurable) is None


class TestPausedStep:
    async def test_the_step_pending_at_the_reply_address_is_the_one_answered(self) -> None:
        await _paused("h1", "conv-1")

        assert await paused_step(WEB_TURN) == PausedStep(handoff_id="h1", reason="Sign in")

    async def test_a_settled_step_is_no_longer_answered(self) -> None:
        await _paused("h1", "conv-1")
        await resolve_handoff("h1", HandoffDecision.CONTINUE, USER)

        assert await paused_step(WEB_TURN) is None

    async def test_another_users_step_is_not_theirs_to_answer(self) -> None:
        await _paused("h1", "conv-1", user_id="someone-else")

        async with captured_wide_event() as event:
            assert await paused_step(WEB_TURN) is None

        [warning] = event["warnings"]
        assert warning["msg"] == (
            f"{LogTag.BROWSER} Paused step ignored: the handoff belongs to another user"
        )
        assert (warning["browser"], warning["user_id"]) == ({"handoff_id": "h1"}, USER)

    async def test_a_step_whose_record_expired_is_not_answered(self) -> None:
        await _paused("h1", "conv-1")
        await redis_cache.delete(f"{BROWSER_HANDOFF_KEY_PREFIX}h1")

        assert await paused_step(WEB_TURN) is None
