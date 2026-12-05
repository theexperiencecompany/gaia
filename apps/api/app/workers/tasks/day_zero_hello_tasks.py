"""Day-zero hello: GAIA's first text after a user links a chat platform.

Enqueued from PlatformLinkService.link_account on a brand-new chat link. One structured
model call writes a short greeting, posted into the platform DM through
post_to_platform_chat. Fires once per user, ever.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, Field

from app.agents.core.background.platform_chat import ProactiveMessage, post_to_platform_chat
from app.agents.llm.client import ainvoke_structured, metered_config
from app.agents.prompts.briefing_prompts import build_day_zero_hello_prompt
from app.constants.notifications import ProactiveMessageClass
from app.constants.platform_links import (
    DAY_ZERO_HELLO_HELD_JOB_ID,
    DAY_ZERO_HELLO_HOLD_SECONDS,
    DAY_ZERO_HELLO_MAX_HOLDS,
    DAY_ZERO_HELLO_TASK,
)
from app.db.repositories.bot_sessions import bot_session_repository
from app.db.repositories.briefing_state import briefing_state_repository
from app.db.repositories.users import user_repository
from app.models.briefing_state_models import BriefingStateDocument
from app.models.chat_models import ConversationSource
from app.models.conversation_log_models import DisplayState
from app.models.user_models import UserDocument
from app.services.analytics_service import capture
from app.services.bot_service import BotService
from app.services.briefing.clock import resolve_clock
from app.services.briefing.goals import format_goal_block, stated_goals
from app.services.briefing.run_times import next_brief_lands, user_brief_slots
from app.services.conversation.runtime import runtime_ports
from app.services.delivery.chat_channel import ChatChannel, channel_for
from app.services.outbound_delivery import OutboundResult
from app.utils.auth_utils import build_user_context
from app.utils.errors import ConversationNotFoundError
from app.utils.timezone import as_utc
from app.utils.user_display import display_first_name
from app.workers.queue import enqueue_worker_job
from app.workers.task_envelope import ArqJobContext
from shared.py.analytics import UserId
from shared.py.analytics.catalog.briefings import BriefingDayZeroHelloSent
from shared.py.conversation_wire import NEW_MESSAGE_BREAKER
from shared.py.wide_events import UserContext, log, wide_task

# Only greet accounts young enough that a first hello still makes sense; an old
# account linking a platform for the first time is not a day-zero moment.
DAY_ZERO_MAX_ACCOUNT_AGE_DAYS = 14


class HelloBubbles(BaseModel):
    """The model's hello: one or two chat bubbles, in send order."""

    bubbles: list[str] = Field(min_length=1, max_length=2)


async def send_day_zero_hello(
    ctx: ArqJobContext, user_id: str, platform: str, held: int = 0
) -> str:
    """Send GAIA's first hello to a freshly-linked chat platform, once per user.

    Guards (all must hold): no prior day_zero_hello flag, account created within
    DAY_ZERO_MAX_ACCOUNT_AGE_DAYS, and the platform is still linked. A failing guard is a
    normal skip. While the chat is busy with the user's first task the hello is held and the
    job queues itself again (held counts the holds), so it never lands inside that task.
    """
    async with wide_task(DAY_ZERO_HELLO_TASK, user=UserContext(id=user_id)):
        log.set(platform=platform)
        source = ConversationSource.coerce(platform)
        if source is None:
            log.set(skipped="unsupported_platform")
            return f"skip {user_id}: unsupported platform {platform}"

        user = await user_repository.get(user_id)
        if user is None:
            log.set(skipped="unknown_user")
            return f"skip {user_id}: unknown user"

        state = await briefing_state_repository.state_for(user_id)
        if state.day_zero_hello is not None:
            log.set(skipped="already_sent")
            return f"skip {user_id}: day-zero hello already sent"

        created_at = as_utc(user.created_at)
        account_too_old = created_at is None or datetime.now(UTC) - created_at > timedelta(
            days=DAY_ZERO_MAX_ACCOUNT_AGE_DAYS
        )
        if account_too_old:
            log.set(skipped="account_too_old")
            return f"skip {user_id}: account older than {DAY_ZERO_MAX_ACCOUNT_AGE_DAYS} days"

        # The hello greets the account the user just connected, whatever their order says.
        channel = channel_for(user, source)
        if channel is None:
            log.set(skipped="not_linked")
            return f"skip {user_id}: {platform} not linked"

        if await _held_for_busy_chat(ctx, user_id, channel, held):
            return f"held {user_id}: chat busy"
        return await _write_and_send(ctx, user_id, user, state, channel, held)


async def _write_and_send(
    ctx: ArqJobContext,
    user_id: str,
    user: UserDocument,
    state: BriefingStateDocument,
    channel: ChatChannel,
    held: int,
) -> str:
    """Write the hello and post it, unless the user started a task while it was being written."""
    goals = await stated_goals(user_id)
    has_goal = bool(goals)
    prompt = build_day_zero_hello_prompt(
        first_name=display_first_name(user) or "there",
        goal_block=format_goal_block(goals),
        has_goal=has_goal,
        first_brief=next_brief_lands(
            user_brief_slots(user, state.schedule),
            resolve_clock(user.timezone).now_local,
        ),
    )
    auth_user = build_user_context(user, auth_provider=None)
    hello = await ainvoke_structured(
        HelloBubbles, prompt, label=DAY_ZERO_HELLO_TASK, config=metered_config(user_id)
    )
    bubbles = [bubble.strip() for bubble in hello.bubbles if bubble.strip()]
    # The user may have started a task while the hello was being written.
    if await _held_for_busy_chat(ctx, user_id, channel, held):
        return f"held {user_id}: chat busy"

    result = await post_to_platform_chat(
        user=auth_user,
        channel=channel,
        message=ProactiveMessage(
            notice_id=f"day-zero-hello:{user_id}",
            text=NEW_MESSAGE_BREAKER.join(bubbles),
            origin="day-zero hello",
            message_class=ProactiveMessageClass.USER_TRIGGERED,
        ),
    )
    if result is not OutboundResult.PUBLISHED:
        # Nothing landed, so leave the once-ever flag unset: a later relink can still greet them.
        log.set(skipped="publish_skipped")
        return f"skip {user_id}: publish skipped ({channel.source.value})"

    await briefing_state_repository.mark_day_zero_hello_sent(user_id, channel.source.value)
    capture(
        UserId(user_id), BriefingDayZeroHelloSent(platform=channel.source.value, has_goal=has_goal)
    )
    log.set(bubbles=len(bubbles), has_goal=has_goal)
    return f"sent day-zero hello to {user_id} on {channel.source.value}"


async def _held_for_busy_chat(
    ctx: ArqJobContext, user_id: str, channel: ChatChannel, held: int
) -> bool:
    """Queue the hello again for later when the chat is busy; after the last hold it goes out regardless."""
    session = await bot_session_repository.get_by_session_key(
        BotService.build_session_key(channel.source.value, channel.platform_user_id, None)
    )
    if session is None:
        return False
    try:
        state = await runtime_ports().log.state(session.conversation_id, user_id)
    except ConversationNotFoundError:
        # A deleted chat runs no task; delivery recreates the conversation on the same session.
        log.set(held_for="none_conversation_deleted")
        return False
    if state.display is DisplayState.IDLE:
        return False
    if held >= DAY_ZERO_HELLO_MAX_HOLDS:
        log.set(sent_while_busy=True)
        return False
    await enqueue_worker_job(
        ctx["redis"],
        DAY_ZERO_HELLO_TASK,
        user_id,
        channel.source.value,
        held + 1,
        _job_id=DAY_ZERO_HELLO_HELD_JOB_ID.format(
            user_id=user_id, platform=channel.source.value, held=held + 1
        ),
        _defer_by=DAY_ZERO_HELLO_HOLD_SECONDS,
    )
    log.set(held=held + 1, held_for="chat_busy")
    return True
