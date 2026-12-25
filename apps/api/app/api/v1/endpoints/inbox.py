"""The Inbox desk's page: the rest of the mail in groups, and the replies GAIA sends by itself."""

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.v1.dependencies.oauth_dependencies import get_user_id
from app.constants.mail_groups import MAY_GO_BY_ITSELF, ReplyKind
from app.decorators import tiered_rate_limit
from app.schemas.inbox import InboxMailResponse, ReplyHabitRequest, ReplyHabitsResponse
from app.services.mail import inbox_view
from app.services.tasks.errors import rule_broken
from app.services.tasks.same_questions import sort_inbox
from shared.py.wide_events import log

router = APIRouter(prefix="/inbox")

UserId = Annotated[str, Depends(get_user_id)]


@router.get("/mail")
async def get_inbox_mail(user_id: UserId) -> InboxMailResponse:
    """List the recent mail no task follows, in groups, as it was last sorted."""
    log.set(user={"id": user_id}, inbox={"operation": "list"})
    return InboxMailResponse(groups=await inbox_view.mail_in_groups(user_id))


@router.post("/sort")
@tiered_rate_limit("task_operations")
async def sort_inbox_mail(user_id: UserId) -> InboxMailResponse:
    """Sort what came since, at most once every few minutes, and list the mail again."""
    log.set(user={"id": user_id}, inbox={"operation": "sort"})
    await sort_inbox(user_id)
    return InboxMailResponse(groups=await inbox_view.mail_in_groups(user_id))


@router.get("/reply-habits")
async def list_reply_habits(user_id: UserId) -> ReplyHabitsResponse:
    """List the kinds of reply that may go by themselves, and how the user has taken each."""
    log.set(user={"id": user_id}, inbox={"operation": "list_habits"})
    return ReplyHabitsResponse(habits=await inbox_view.reply_habits(user_id))


@router.put("/reply-habits/{kind}")
@tiered_rate_limit("task_operations")
async def decide_reply_habit(
    kind: ReplyKind, request: ReplyHabitRequest, user_id: UserId
) -> ReplyHabitsResponse:
    """Let GAIA send a kind of reply by itself, or have it ask."""
    log.set(
        user={"id": user_id},
        inbox={"operation": "decide_habit", "kind": kind.value, "is_auto": request.is_auto},
    )
    if kind not in MAY_GO_BY_ITSELF:
        raise rule_broken("GAIA always asks before it sends one of these")
    await inbox_view.decide_habit(user_id, kind, is_auto=request.is_auto)
    return ReplyHabitsResponse(habits=await inbox_view.reply_habits(user_id))
