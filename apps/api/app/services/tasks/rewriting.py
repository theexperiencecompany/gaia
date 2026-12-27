"""Making the change a user asks for in one text GAIA wrote, while they look at it: nothing is sent or saved."""

from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field

from app.agents.prompts.task_rewrite_prompts import (
    REWRITE_PROMPT,
    REWRITE_REJECTED,
    REWRITE_UNREADABLE,
)
from app.constants.tasks import REWRITE_LABEL
from app.schemas.tasks import TaskRewriteRequest, TaskRewriteResponse
from app.services.analytics_service import capture
from app.services.checked_call import CheckedCall, Rejected, checked_structured_call
from app.services.hil.utils import untrusted_fence
from app.services.mail.email_verdict import user_profile
from app.services.tasks.asking_about import is_answered
from app.services.tasks.asks import asks_of
from app.services.tasks.instead import set_aside
from app.services.tasks.reading import require_task
from shared.py.analytics import UserId
from shared.py.analytics.catalog.tasks import TaskAskRewritten

_ATTEMPTS = 2


class _Rewritten(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_change: bool = Field(description="False when what they wrote is no change to the text")
    text: str = Field(description="The whole text with the change made, and nothing else")


async def rewrite(user_id: str, task_id: str, request: TaskRewriteRequest) -> TaskRewriteResponse:
    """Return the text with the change made; none when they asked about it, or want something else, which GAIA then does."""
    task = await require_task(user_id, task_id)
    fence, about = untrusted_fence(), await user_profile(user_id)
    parts = [
        f"What GAIA knows of the user:\n{about}" if about else "",
        f"WHAT IT IS FOR\n{task.title}" + (f"\n{task.body}" if task.body else ""),
        f"WHO IT GOES TO\n{request.to}" if request.to else "",
        f"THE TEXT\n{fence}\n{request.text}\n{fence}",
        f"THE CHANGE THEY WANT\n{request.change}",
    ]

    async def _held(answer: _Rewritten) -> _Rewritten | Rejected[_Rewritten]:
        if answer.text.strip() or not answer.is_change:
            return answer
        return Rejected(["text is empty"], REWRITE_REJECTED)

    written = await checked_structured_call(
        user_id,
        REWRITE_PROMPT + "\n\n".join(part for part in parts if part),
        CheckedCall[_Rewritten, _Rewritten](
            area="task_rewrite",
            name="rewrite",
            schema=_Rewritten,
            label=REWRITE_LABEL,
            attempts=_ATTEMPTS,
            check=_held,
            unreadable=lambda problems, reply: REWRITE_UNREADABLE.format(
                problems="; ".join(problems), reply=reply
            ),
            salvage=None,
        ),
    )
    if not written.is_change:
        ask = (await asks_of(user_id, datetime.now(UTC))).get(task_id)
        if ask is not None and await is_answered(user_id, ask, request.change):
            return TaskRewriteResponse(text=None, is_answered=True)
        await set_aside(user_id, task, request)
        return TaskRewriteResponse(text=None)
    capture(UserId(user_id), TaskAskRewritten())
    return TaskRewriteResponse(text=written.text.strip())
