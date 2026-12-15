"""Every app with news is said: by an item of its own, or by a note that covers its group.

The pool's items group by the app they came from. A group holding news is covered when the
composition places one of its items or writes a note naming it in covers. The check sends a
composition back naming each group it left unsaid; past the retries the composer gets one more
rewrite with those groups' facts, and a group still unsaid is logged as an error: code never
writes the line itself.
"""

from app.agents.prompts import brief_check_prompts as says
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
    """Return the app groups with news the composition neither places an item of nor covers in a note.

    GAIA's own work is no app: its must-show items are owed on their own, the rest is the composer's call.
    """
    placed = {item.id for block in composition.blocks for item in placed_items(block)}
    covered = {
        group
        for block in composition.blocks
        if isinstance(block, ComposedNote)
        for group in block.covers
    }
    news = news_groups(pool)
    return [
        group
        for group, ids in pool_groups(pool).items()
        if group in news
        and pool.items[ids[0]].source != GAIA_SOURCE
        and group not in covered
        and placed.isdisjoint(ids)
    ]


def coverage_problems(composition: BriefComposition, pool: FactPool) -> list[str]:
    """Name each group with news the composition leaves unsaid, for the composer to cover."""
    missing = uncovered(composition, pool)
    if not missing:
        return []
    return [says.GROUPS_LEFT_OUT.format(groups=_named(missing, pool))]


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


def _named(groups: list[str], pool: FactPool) -> str:
    news = news_groups(pool)
    return ", ".join(f"{group} ({_app(news[group], pool)})" for group in groups)
