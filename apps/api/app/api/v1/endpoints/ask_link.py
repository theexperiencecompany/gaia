"""What waits for the user, opened from a message: the token in the link stands in for a sign-in."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header

from app.decorators.entitlements import require_active_subscription
from app.decorators.rate_limiting import enforce_tiered_limit
from app.memory.user_time import resolve_user_timezone
from app.schemas.tasks import (
    LinkAnswerRequest,
    LinkAnswerResponse,
    LinkAsksResponse,
    TaskRewriteRequest,
    TaskRewriteResponse,
)
from app.services.tasks import ask_cards, rewriting
from app.services.tasks.ask_link import asked_of
from shared.py.wide_events import log

router = APIRouter(prefix="/asks/link")

_FEATURE = "task_operations"


async def get_link_owner(
    x_gaia_ask_link: Annotated[str, Header(description="The token after the # of the link")],
) -> str:
    """Return whose link it is, else 401; 402 when their plan has lapsed."""
    user_id = await asked_of(x_gaia_ask_link)
    await require_active_subscription(user_id, feature=_FEATURE)
    log.set(user={"id": user_id})
    return user_id


LinkOwner = Annotated[str, Depends(get_link_owner)]


@router.get("")
async def list_link_asks(user_id: LinkOwner) -> LinkAsksResponse:
    """List everything that waits for whoever the link is for."""
    log.set(user_task={"operation": "list_by_link"})
    zone = await resolve_user_timezone(user_id)
    return LinkAsksResponse(tasks=await ask_cards.cards_of(user_id, zone.value))


@router.post("/{task_id}")
async def answer_link_ask(
    task_id: str, request: LinkAnswerRequest, user_id: LinkOwner
) -> LinkAnswerResponse:
    """Answer one of them; a yes or a no counts in a few seconds unless undone."""
    log.set(
        user_task={"operation": "answer_by_link", "id": task_id, "answer": request.answer.value}
    )
    await enforce_tiered_limit(user_id, _FEATURE)
    zone = await resolve_user_timezone(user_id)
    return LinkAnswerResponse(
        is_still_asked=await ask_cards.answer_card(user_id, task_id, request, zone.value)
    )


@router.post("/{task_id}/rewrite")
async def rewrite_link_text(
    task_id: str, request: TaskRewriteRequest, user_id: LinkOwner
) -> TaskRewriteResponse:
    """Change one text on a card the way they say; nothing is sent, and nothing is kept until they say yes."""
    log.set(user_task={"operation": "rewrite_by_link", "id": task_id})
    await enforce_tiered_limit(user_id, _FEATURE)
    return TaskRewriteResponse(text=await rewriting.rewrite(user_id, task_id, request))
