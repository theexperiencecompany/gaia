"""Whether a scout's replay read everything its watch covers, so a row it no longer returns is gone.

A read is complete only when nothing could have cut it short: every source step returned fewer
items than any page size it asked for, no source repeats over a list (a capped fan-out), and the
extraction stayed under the signal ceiling. A read that cannot be proven complete marks nothing gone.
"""

from collections.abc import Mapping, Sequence

from app.constants.scouts import SCOUT_PAGE_SIZE_ARGS, SCOUT_SIGNAL_CEILING
from app.models.playbook_models import ForEachStep, PlaybookBody
from app.models.scout_models import SignalSource
from app.services.workflow.playbook.evaluator import StepResult, resolve_step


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
    results = {step_id: StepResult(value=value) for step_id, value in values.items()}
    for source in sources:
        step = steps.get(source.step_id)
        if step is None or isinstance(step, ForEachStep):
            return False
        path = f"{source.step_id}.{source.items_path}" if source.items_path else source.step_id
        items = resolve_step(f"$steps.{path}", path, results)
        if not isinstance(items, list):
            return False
        if any(_fills(step.args.get(name), len(items)) for name in SCOUT_PAGE_SIZE_ARGS):
            return False
    return True


def _fills(page_size: object, returned: int) -> bool:
    return isinstance(page_size, int) and not isinstance(page_size, bool) and returned >= page_size
