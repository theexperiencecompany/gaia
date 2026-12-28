"""The day review's jobs: making sure it exists, and waking a chat it chose."""

from app.agents.core.background.executor_runner import deliver_to_executor
from app.agents.prompts.day_review_prompts import LOOKING_BACK_TASK
from app.api.v1.middleware.tiered_rate_limiter import CostBudgetExceededException
from app.config.rate_limits import PRIMARY_METERED_FEATURE
from app.constants.agents import AgentTag
from app.decorators import enforce_cost_budget
from app.decorators.entitlements import is_paid
from app.services.analytics_service import capture
from app.services.todos.day_review import mark_woken, provision_day_review, wake_refusal
from app.utils.auth_utils import require_owner
from app.workers.task_envelope import ArqJobContext
from shared.py.analytics import UserId
from shared.py.analytics.catalog.todos import TodosDayReviewChatWoken
from shared.py.wide_events import log


async def provision_day_review_task(_ctx: ArqJobContext, user_id: str) -> str:
    """Open or re-arm the user's day review."""
    await provision_day_review(user_id)
    return f"provision_day_review {user_id}"


async def wake_reviewed_chat(
    _ctx: ArqJobContext, user_id: str, conversation_id: str, message: str
) -> str:
    """Hand the review's message to the chat's executor, at most once.

    The chat is marked before the hand over: a job run again finds it woken and does nothing,
    since a wake lost to a crash costs less than the same work done twice. With the allowance
    spent it stays asleep, or its only words would be about a limit nobody there ran into.
    """
    if not await is_paid(user_id):
        log.set_ns("day_review", operation="wake", outcome="skipped_unpaid")
        return f"not_woken:{conversation_id} (unpaid)"
    if refusal := await wake_refusal(user_id, conversation_id):
        log.set_ns("day_review", operation="wake", outcome=refusal.name.lower())
        return f"not_woken:{conversation_id} ({refusal.name.lower()})"
    try:
        await enforce_cost_budget(user_id, feature_key=PRIMARY_METERED_FEATURE)
    except CostBudgetExceededException:
        log.set_ns("day_review", operation="wake", outcome="allowance_spent")
        return f"not_woken:{conversation_id} (allowance_spent)"
    await mark_woken(user_id, conversation_id)
    await deliver_to_executor(
        conversation_id,
        await require_owner(user_id),
        LOOKING_BACK_TASK.format(message=message, conversation_id=conversation_id),
        tag=AgentTag.LOOKING_BACK,
    )
    capture(UserId(user_id), TodosDayReviewChatWoken())
    log.set_ns("day_review", operation="wake", outcome="woken")
    return f"woken:{conversation_id}"
