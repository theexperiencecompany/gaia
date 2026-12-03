"""Every app waiting on the user gets its say: one app's rows never crowd out the rest.

With BRIEF_SPREAD_MIN_APPS or more apps holding news that needs the user, a brief places at
least one item of each, and no app holds more than its share of what is placed while another's
asks go unsaid. The check sends a composition back once; repair then places each app's first
ask the composer still left out.
"""

from collections import Counter
from collections.abc import Iterable
import math

from app.agents.prompts import brief_check_prompts as says
from app.constants.briefing import BRIEF_SPREAD_MIN_APPS, GAIA_SOURCE
from app.services.briefing.fact_pool.pool import FactPool


def waiting_apps(pool: FactPool) -> dict[str, list[int]]:
    """Return each app's news items that need the user, in pool order, once enough apps hold some."""
    by_app: dict[str, list[int]] = {}
    for item_id, candidate in pool.items.items():
        if candidate.source != GAIA_SOURCE and candidate.state.needs_you and candidate.is_news:
            by_app.setdefault(candidate.source, []).append(item_id)
    return by_app if len(by_app) >= BRIEF_SPREAD_MIN_APPS else {}


def spread_problems(placed: Iterable[int], pool: FactPool) -> list[str]:
    """Return each app the placed items leave out, and each that holds past its share while one is."""
    waiting = waiting_apps(pool)
    if not waiting:
        return []
    placed_ids = set(placed)
    counts = Counter(pool.items[i].source for i in placed_ids if i in pool.items)
    left_out = [app for app in waiting if not counts[app]]
    unsaid = any(set(ids) - placed_ids for ids in waiting.values())
    share = math.ceil(sum(counts[app] for app in waiting) / len(waiting))
    problems = [says.APP_LEFT_OUT.format(app=_name(pool, waiting[app])) for app in left_out]
    if unsaid:
        problems += [
            says.APP_OVER_SHARE.format(app=_name(pool, ids), count=counts[app], share=share)
            for app, ids in waiting.items()
            if counts[app] > share
        ]
    return problems


def owed_for_spread(placed: Iterable[int], pool: FactPool) -> list[int]:
    """Return the first ask of each waiting app the placed items leave out."""
    placed_ids = set(placed)
    return [ids[0] for ids in waiting_apps(pool).values() if placed_ids.isdisjoint(ids)]


def _name(pool: FactPool, ids: list[int]) -> str:
    return pool.items[ids[0]].app
