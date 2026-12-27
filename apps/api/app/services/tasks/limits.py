"""Whether the most a payment may cost, as GAIA understood it, is what the user's own words on the task say.

A figure is looked for each time it is shown. Words like "not more than twenty bucks" are read by the
small judge, once, when the user is asked about the payment; its answer stays with the stored call.
"""

from collections.abc import Mapping
from dataclasses import replace

from app.constants.browser import SUBMIT_COST_ARGUMENT, SUBMIT_LIMIT_SET_IN_ARGUMENT, BrowserTool
from app.db.repositories.tasks import task_repository
from app.models.step_cost_models import StepCost
from app.models.task_ask_models import AskCost
from app.models.task_models import TaskDocument
from app.services.browser.step_cost import over, stands_in
from app.services.hil.fingerprint import canonical_digest
from app.services.hil.utils import GatedCall
from app.services.tasks.judging import sets_limit


def cost_of(tool_name: str, args: Mapping[str, object]) -> StepCost | None:
    """Return what a call pays, as its page said it; None for one that pays for nothing, or whose price was not read."""
    kept = args.get(SUBMIT_COST_ARGUMENT) if tool_name == BrowserTool.SUBMIT else None
    return StepCost.model_validate(kept) if kept is not None else None


async def with_limit_read(user_id: str, task_id: str, call: GatedCall) -> GatedCall:
    """Return a task's call with what its words say of the limit a payment goes past; any other call as it is.

    A judge that cannot be asked leaves the limit unsaid, so the payment is asked for without the warning.
    """
    cost = cost_of(call.name, call.args)
    if cost is None:
        return call
    task = await task_repository.get(task_id, user_id=user_id)
    set_in: str | None = None
    if cost.limit is not None and task is not None and over(cost.total, cost.limit) is not None:
        words = _own_words(task)
        if not stands_in(cost.limit, words) and await sets_limit(
            user_id, "\n".join(words), cost.limit
        ):
            set_in = canonical_digest(words)
    return replace(call, args={**call.args, SUBMIT_LIMIT_SET_IN_ARGUMENT: set_in})


def past_their_limit(cost: AskCost, task: TaskDocument) -> str | None:
    """Return by how much a payment goes past the most the user said, when what they gave the task does say that."""
    if cost.limit is None:
        return None
    words = _own_words(task)
    # Words changed since they were read may set another limit, so they say nothing until they are read again.
    is_theirs = stands_in(cost.limit, words) or cost.limit_set_in == canonical_digest(words)
    return over(cost.total, cost.limit) if is_theirs else None


def _own_words(task: TaskDocument) -> list[str]:
    return [task.title, *(task.body or "").splitlines()]
