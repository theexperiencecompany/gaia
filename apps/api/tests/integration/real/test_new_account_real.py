"""A brand-new account is new to the phone until its owner says something, whatever signing up sets off.

The real sign-up path on real Postgres and Redis, and a real ARQ worker over every task the
production one runs, so a job signing up queues one day is covered without touching this file.
Outbound email, analytics and the chat-app publish are the substituted seams.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import cast
from unittest.mock import AsyncMock, patch
import uuid

from arq.connections import ArqRedis
from arq.typing import WorkerCoroutine
from arq.worker import Function, Worker
import pytest

from app.agents.core.background.platform_chat import ProactiveMessage, post_to_platform_chat
from app.api.v1.endpoints.bot_links import _persist_first_contact
from app.constants.notifications import ProactiveMessageClass
from app.db.repositories.users import user_repository
from app.models.bot_models import RedeemLinkCodeRequest
from app.models.chat_models import ConversationSource
from app.models.conversation_log_models import UserMessage
from app.models.user_models import AuthenticatedUser
from app.services.conversation.log_store import ConversationLogStore
from app.services.conversation_service import get_conversations
from app.services.delivery.chat_channel import ChatChannel
from app.services.oauth.oauth_service import store_user_info
from app.services.onboarding.onboarding_service import get_user_onboarding_status
from app.services.platform_link_service import PlatformLinkService, open_platform_chat
from app.worker import TASK_FUNCTIONS

pytestmark = pytest.mark.service

TELEGRAM_ID = "tg-new-account"


async def _run_queued_jobs(pool: ArqRedis) -> int:
    worker = Worker(
        # arq types a task by its whole signature; the registry only promises what it returns.
        functions=cast(list[Function | WorkerCoroutine], TASK_FUNCTIONS),
        redis_pool=pool,
        burst=True,
        poll_delay=0,
        handle_signals=False,
    )
    await worker.main()
    assert worker.jobs_failed == 0
    return worker.jobs_complete


async def _has_used_gaia(user_id: str) -> bool:
    return (await get_user_onboarding_status(user_id)).has_used_gaia


@pytest.fixture
async def newcomer(
    arq_pool: ArqRedis, conversation_runtime: ConversationLogStore
) -> AsyncIterator[str]:
    """Sign someone up the way every sign-in callback does, then run what that queued."""
    await arq_pool.flushdb()
    tasks = "app.workers.tasks.signup_email_tasks"
    with (
        patch(f"{tasks}.send_welcome_email", AsyncMock()) as welcome,
        patch(f"{tasks}.add_marketing_contact", AsyncMock()),
        patch("app.services.oauth.oauth_service.track_signup"),
    ):
        user_id, is_new = await store_user_info(
            "Ada", f"{uuid.uuid4().hex}@example.com", None, auth_method="AppleOAuth"
        )
        assert is_new
        assert await _run_queued_jobs(arq_pool) >= 1
        welcome.assert_awaited_once()
    yield user_id
    await arq_pool.flushdb()
    await user_repository.delete(user_id)


async def test_signing_up_does_not_look_like_having_used_gaia(newcomer: str) -> None:
    status = await get_user_onboarding_status(newcomer)

    assert (status.completed, status.has_used_gaia) == (False, False)


async def test_linking_a_chat_app_first_leaves_them_new_until_they_write(
    newcomer: str, conversation_runtime: ConversationLogStore
) -> None:
    user = AuthenticatedUser(user_id=newcomer)
    await PlatformLinkService.link_account(newcomer, "telegram", TELEGRAM_ID)
    opener = RedeemLinkCodeRequest(
        platform="telegram",
        platform_user_id=TELEGRAM_ID,
        code="c" * 32,
        first_message="Hi GAIA",
    )
    await _persist_first_contact(newcomer, opener, ["Hey, it's GAIA."])
    await post_to_platform_chat(
        user=user,
        channel=ChatChannel(ConversationSource.TELEGRAM, TELEGRAM_ID),
        message=ProactiveMessage(
            notice_id="hello",
            text="What's on your plate?",
            origin="day-zero hello",
            message_class=ProactiveMessageClass.URGENT,
        ),
    )
    assert await _has_used_gaia(newcomer) is False

    chat = await open_platform_chat(newcomer, "telegram", user)
    await conversation_runtime.append(
        chat, newcomer, UserMessage(id="u1", text="book it", surface=ConversationSource.TELEGRAM)
    )
    assert (await get_conversations(user)).conversations == []
    assert await _has_used_gaia(newcomer) is True
