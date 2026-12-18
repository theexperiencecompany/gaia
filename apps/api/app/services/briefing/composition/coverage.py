"""Every app whose news needs the user is said: by an item of its own, or a note that covers its group.

The pool's items group by the app they came from. A group whose news holds something waiting on
the user is covered when the composition places one of its items or writes a note naming it in
covers; news that needs nothing is the composer's call, never a recap line to fill. A held composition
that leaves a group unsaid gets one more rewrite with those groups' facts, and a group still
unsaid is logged as an error: code never writes the line itself.
"""

from app.constants.briefing import GAIA_SOURCE
from app.models.brief_composition_models import (
    BriefComposition,
    ComposedNote,
    placed_items,
)
from app.services.briefing.fact_pool.groups import news_groups, pool_groups
from app.services.briefing.fact_pool.pool import FactPool
from app.services.briefing.fact_pool.render import item_line


def uncovered(composition: BriefComposition, pool: FactPool) -> list[str]:
    """Return the app groups with news for the user the composition neither places nor covers in a note.

    GAIA's own work is no app: its must-show items are owed on their own, the rest is the composer's call.
    """
    placed = {item.id for block in composition.blocks for item in placed_items(block)}
    covered = {
        group
        for block in composition.blocks
        if isinstance(block, ComposedNote)
        for group in block.covers
    }
    asks = {
        group
        for group, ids in news_groups(pool).items()
        if any(pool.items[i].state.needs_you for i in ids)
    }
    return [
        group
        for group, ids in pool_groups(pool).items()
        if group in asks
        and pool.items[ids[0]].source != GAIA_SOURCE
        and group not in covered
        and placed.isdisjoint(ids)
    ]


def unsaid_facts(groups: list[str], pool: FactPool) -> str:
    """Lay out each unsaid group's news items, line by line, for the composer's last rewrite."""
    clock = pool.context.clock
    news = news_groups(pool)
    return "\n".join(
        f"{group} ({_app(news[group], pool)}):\n"
        + "\n".join(item_line(i, pool.items[i], clock) for i in news[group])
        for group in groups
    )


def _app(ids: list[int], pool: FactPool) -> str:
    return pool.items[ids[0]].app
