"""Every app with news is said: by an item of its own, or by a note that covers its group.

The pool's items group by the app they came from. A group holding news is covered when the
composition places one of its items or writes a note naming it in covers. The check sends a
composition back once naming each group it left unsaid; past that, code adds one line that
names them ("Also: Linear (3 new)").
"""

from app.agents.prompts import brief_check_prompts as says
from app.agents.prompts.brief_fact_prompts import ALSO_LINE, ALSO_LINE_GROUP, ALSO_LINE_MORE
from app.constants.briefing import BRIEF_NOTE_MAX_CHARS
from app.models.brief_composition_models import (
    BriefComposition,
    ComposedNote,
    placed_items,
)
from app.services.briefing.fact_pool.groups import news_groups, pool_groups
from app.services.briefing.fact_pool.pool import FactPool


def uncovered(composition: BriefComposition, pool: FactPool) -> list[str]:
    """Return the groups with news the composition neither places an item of nor covers in a note."""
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
        if group in news and group not in covered and placed.isdisjoint(ids)
    ]


def coverage_problems(composition: BriefComposition, pool: FactPool) -> list[str]:
    """Name each group with news the composition leaves unsaid, for the composer to cover."""
    missing = uncovered(composition, pool)
    if not missing:
        return []
    return [says.GROUPS_LEFT_OUT.format(groups=_named(missing, pool))]


def also_note(groups: list[str], pool: FactPool) -> ComposedNote | None:
    """Return the line code adds for groups the composer never covered; None when there are none."""
    news = news_groups(pool)
    parts = [
        ALSO_LINE_GROUP.format(app=_app(news[group], pool), count=len(news[group]))
        for group in groups
    ]
    if not parts:
        return None
    named = len(parts)
    text = ALSO_LINE.format(groups=", ".join(parts))
    while len(text) > BRIEF_NOTE_MAX_CHARS and named > 1:
        named -= 1
        more = ALSO_LINE_MORE.format(count=len(parts) - named)
        text = ALSO_LINE.format(groups=", ".join(parts[:named]) + more)
    return ComposedNote(kind="note", text=text, covers=groups)


def _app(ids: list[int], pool: FactPool) -> str:
    return pool.items[ids[0]].app


def _named(groups: list[str], pool: FactPool) -> str:
    news = news_groups(pool)
    return ", ".join(f"{group} ({_app(news[group], pool)})" for group in groups)
