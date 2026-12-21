"""Whether a scout call's replay read everything it watches, so a row it no longer returns is gone.

A call's read is complete only when nothing could have cut it short: it returned fewer items than
any page size it asked for, it does not repeat over a lookup (a capped fan-out), and its records
stayed under the signal ceiling. A read that cannot be proven complete marks nothing gone.
"""

from collections.abc import Mapping

from app.constants.scouts import SCOUT_PAGE_SIZE_ARGS, SCOUT_SIGNAL_CEILING
from app.models.scout_models import RecipeCall
from app.services.briefing.scouts.reader import answer_of, source_items


def call_is_complete(call: RecipeCall, values: Mapping[str, object], extracted: int) -> bool:
    """Say whether the call's answer holds every item it watches."""
    if extracted >= SCOUT_SIGNAL_CEILING or call.fans_out or call.source is None:
        return False
    if call.source.account:
        return True
    returned = len(source_items(call.source, {call.step_id: answer_of(values.get(call.step_id))}))
    step = call.steps[-1]
    if any(_may_fill(step.args.get(name), returned) for name in SCOUT_PAGE_SIZE_ARGS):
        return False
    # A returned row the reader skipped is in no memory, so a complete read would call it gone.
    return returned <= extracted


def _may_fill(page_size: object, returned: int) -> bool:
    """Whether the read may have stopped at its page: a full page, or a size only the replay knew."""
    if page_size is None or isinstance(page_size, bool):
        return False
    if isinstance(page_size, str):
        if not page_size.strip().isdigit():
            return True
        page_size = int(page_size)
    return not isinstance(page_size, int) or returned >= page_size
