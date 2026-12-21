"""Whether a scout's replay read everything its watch covers, so a row it no longer returns is gone.

A read is complete only when nothing could have cut it short: every source step returned fewer
items than any page size it asked for, no source repeats over a list (a capped fan-out), and the
extraction stayed under the signal ceiling. A read that cannot be proven complete marks nothing gone.
"""

from collections.abc import Mapping, Sequence

from app.constants.scouts import SCOUT_PAGE_SIZE_ARGS, SCOUT_SIGNAL_CEILING
from app.models.playbook_models import ForEachStep, PlaybookBody
from app.models.scout_models import SignalSource
from app.services.briefing.scouts.extract import source_items


def read_is_complete(
    playbook: PlaybookBody,
    sources: Sequence[SignalSource],
    values: Mapping[str, object],
    extracted: int,
) -> bool:
    """Say whether the replay's results hold every item its sources watch."""
    if extracted >= SCOUT_SIGNAL_CEILING:
        return False
    steps = {step.label: step for step in playbook.steps}
    returned_total = 0
    for source in sources:
        step = steps.get(source.step_id)
        if step is None or isinstance(step, ForEachStep):
            return False
        returned = len(source_items(source, values))
        returned_total += returned
        if any(_may_fill(step.args.get(name), returned) for name in SCOUT_PAGE_SIZE_ARGS):
            return False
    # A returned row the reader skipped is in no memory, so a complete read would call it gone.
    return returned_total <= extracted


def _may_fill(page_size: object, returned: int) -> bool:
    """Whether the read may have stopped at its page: a full page, or a size only the replay knew."""
    if page_size is None or isinstance(page_size, bool):
        return False
    if isinstance(page_size, str):
        if not page_size.strip().isdigit():
            return True
        page_size = int(page_size)
    return not isinstance(page_size, int) or returned >= page_size
