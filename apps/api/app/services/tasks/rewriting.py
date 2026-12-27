"""Making the change a user asks for in one text GAIA wrote, while they look at it: nothing is sent or saved."""

import asyncio
from datetime import UTC, datetime
import re
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from app.agents.prompts.task_rewrite_prompts import (
    REWRITE_LEFT_OPEN,
    REWRITE_PROMPT,
    REWRITE_REJECTED,
    REWRITE_UNREADABLE,
)
from app.constants.tasks import REWRITE_LABEL
from app.models.task_models import TaskAsk, TaskDocument
from app.schemas.tasks import TaskRewriteRequest, TaskRewriteResponse
from app.services.analytics_service import capture
from app.services.checked_call import CheckedCall, Rejected, checked_structured_call
from app.services.hil.utils import untrusted_fence
from app.services.mail.email_verdict import user_profile
from app.services.tasks.asking_about import answer_about
from app.services.tasks.asks import asks_of
from app.services.tasks.instead import set_aside
from app.services.tasks.judging import only_asks
from app.services.tasks.reading import require_task
from shared.py.analytics import UserId
from shared.py.analytics.catalog.tasks import TaskAskRewritten

_ATTEMPTS = 2
#: "[amount]": a place for the user to fill in, which nobody would see before it goes out.
_TO_FILL_IN: Final = re.compile(r"\[[^\[\]\n]{2,60}\](?!\()")


class _Rewritten(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_change: bool = Field(description="False when what they wrote is no change to the text")
    text: str = Field(description="The whole text with the change made, and nothing else")


async def rewrite(user_id: str, task_id: str, request: TaskRewriteRequest) -> TaskRewriteResponse:
    """Return the text with the change made; none when they asked about it, or want something else, which GAIA then does."""
    task = await require_task(user_id, task_id)
    ask = (await asks_of(user_id, datetime.now(UTC))).get(task_id)
    # Read apart from the change: a question worked into the text would go out with it.
    is_question, written = await asyncio.gather(
        _is_question(user_id, ask, request.change), _with_the_change(user_id, task, request)
    )
    if ask is not None and is_question:
        await answer_about(user_id, ask, request.change)
        return TaskRewriteResponse(text=None, is_answered=True)
    if not written.is_change:
        await set_aside(user_id, task, request)
        return TaskRewriteResponse(text=None)
    capture(UserId(user_id), TaskAskRewritten())
    return TaskRewriteResponse(text=written.text.strip())


async def _is_question(user_id: str, ask: TaskAsk | None, words: str) -> bool:
    return ask is not None and await only_asks(user_id, ask.prompt, words)


async def _with_the_change(
    user_id: str, task: TaskDocument, request: TaskRewriteRequest
) -> _Rewritten:
    """Have the change made in the text, with nothing in it left for the user to fill in."""
    fence, about = untrusted_fence(), await user_profile(user_id)
    parts = [
        f"What GAIA knows of the user:\n{about}" if about else "",
        f"WHAT IT IS FOR\n{task.title}" + (f"\n{task.body}" if task.body else ""),
        f"WHO IT GOES TO\n{request.to}" if request.to else "",
        f"THE TEXT\n{fence}\n{request.text}\n{fence}",
        f"THE CHANGE THEY WANT\n{request.change}",
    ]

    async def _held(answer: _Rewritten) -> _Rewritten | Rejected[_Rewritten]:
        if not answer.is_change:
            return answer
        if not answer.text.strip():
            return Rejected(["text is empty"], REWRITE_REJECTED)
        left = set(_TO_FILL_IN.findall(answer.text)) - set(_TO_FILL_IN.findall(request.text))
        if left:
            named = ", ".join(sorted(left))
            return Rejected([f"left to fill in: {named}"], REWRITE_LEFT_OPEN.format(gaps=named))
        return answer

    return await checked_structured_call(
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
