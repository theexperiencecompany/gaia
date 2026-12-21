"""Hold a composition to what code can enforce without writing a word of it.

Code fixes what it can decide alone: an id twice or unknown, a second item titled as an earlier
one, two groups of one state under one heading, a producer's action or outcome, one lead, the
chart cap. Everything the user reads is the model's: what code cannot fix goes back to it.
"""

from app.constants.briefing import (
    MAX_BRIEF_CHARTS,
    MAX_ITEMS_PER_BLOCK,
    BriefOutcome,
)
from app.models.brief_candidate_models import BriefCandidate
from app.models.brief_composition_models import (
    BriefComposition,
    ComposedBlock,
    ComposedItem,
    ComposedItems,
    ComposedLead,
)
from app.models.brief_item_models import GroupState
from app.services.briefing.candidates.subjects import same_text_key
from app.services.briefing.fact_pool.pool import FactPool


def _sided(item: ComposedItem, candidate: BriefCandidate) -> ComposedItem:
    """Give the item its producer's action or outcome, when the producer named one."""
    if candidate.action is not None:
        return item.model_copy(update={"action": candidate.action, "outcome": None})
    if candidate.outcome is not None:
        return item.model_copy(update={"action": None, "outcome": candidate.outcome})
    return item


def _shared_state(items: list[ComposedItem]) -> GroupState | None:
    """Return the one state every item's action or outcome puts it in; None when they differ."""
    states = {
        GroupState.NEEDS_YOU
        if i.action is not None
        else GroupState.IN_PROGRESS
        if i.outcome is BriefOutcome.STARTED
        else GroupState.DONE
        for i in items
    }
    return states.pop() if len(states) == 1 else None


def _kept(
    items: list[ComposedItem],
    pool: FactPool,
    said: tuple[set[int], set[str]],
) -> list[ComposedItem]:
    """Keep a group's items not yet said by id or title; said grows with them.

    A must-show item is never dropped for its title.
    """
    seen, titles = said
    kept: list[ComposedItem] = []
    for item in items:
        candidate = pool.items.get(item.id)
        title = same_text_key(item.title)
        if title in titles and not (candidate is not None and candidate.must_show):
            seen.add(item.id)
            continue
        if candidate is None or item.id in seen:
            continue
        seen.add(item.id)
        titles.add(title)
        kept.append(_sided(item, candidate))
    return kept


def _merged_into_earlier(blocks: list[ComposedBlock], group: ComposedItems) -> bool:
    """Fold the group into an earlier one of its state under its heading, room allowing; False if none."""
    heading = same_text_key(group.heading)
    for at, block in enumerate(blocks):
        if (
            isinstance(block, ComposedItems)
            and block.state is group.state
            and same_text_key(block.heading) == heading
            and len(block.items) + len(group.items) <= MAX_ITEMS_PER_BLOCK
        ):
            blocks[at] = block.model_copy(update={"items": [*block.items, *group.items]})
            return True
    return False


def repaired(composition: BriefComposition, pool: FactPool) -> BriefComposition:
    """Enforce what code decides alone: known ids and titles once each, one group per heading, producers' sides, one lead, the chart cap.

    Every item is the composer's to place: a must-show item it leaves out is sent back, never placed by code.
    """
    seen: set[int] = set()
    # Two items the composer titles alike are one subject to the reader, even from two todos.
    titles: set[str] = set()
    charts = 0
    blocks: list[ComposedBlock] = []
    for block in composition.blocks:
        if isinstance(block, ComposedLead):
            candidate = pool.items.get(block.item.id)
            if blocks or candidate is None:
                continue
            seen.add(block.item.id)
            titles.add(same_text_key(block.item.title))
            blocks.append(block.model_copy(update={"item": _sided(block.item, candidate)}))
        elif isinstance(block, ComposedItems):
            items = _kept(block.items, pool, (seen, titles))
            if not items:
                continue
            state = _shared_state(items) or block.state
            group = block.model_copy(update={"items": items, "state": state})
            if not _merged_into_earlier(blocks, group):
                blocks.append(group)
        elif block.kind == "chart":
            charts += 1
            if charts <= MAX_BRIEF_CHARTS:
                blocks.append(block)
        else:
            blocks.append(block)
    return BriefComposition(blocks=blocks)
