"""The pool's groups: its items by the app they came from, each named by an id the composition covers."""

from app.services.briefing.fact_pool.pool import FactPool

#: A group's id as the pool lays it out and a note's covers names it: G1, G2, in pool order.
GROUP_ID = "G{n}"


def pool_groups(pool: FactPool) -> dict[str, list[int]]:
    """Return each app's items by group id, in pool order; calendar events belong to none."""
    by_source: dict[str, list[int]] = {}
    for item_id, candidate in pool.items.items():
        if not candidate.is_event:
            by_source.setdefault(candidate.source, []).append(item_id)
    return {GROUP_ID.format(n=n): ids for n, ids in enumerate(by_source.values(), start=1)}


def news_groups(pool: FactPool) -> dict[str, list[int]]:
    """Return the groups holding news, each with its news items: the ones the brief must say."""
    news = {
        group: [i for i in ids if pool.items[i].is_news] for group, ids in pool_groups(pool).items()
    }
    return {group: ids for group, ids in news.items() if ids}
