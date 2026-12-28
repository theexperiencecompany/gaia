"""The apps each marketplace page links as similar, picked by what they do.

similar_apps.jsonl holds one app a line, as [app id, [similar app ids, closest first]]. It is
written by scripts/build_similar_apps.py, never by hand.
"""

from functools import cache
import json
from pathlib import Path

SIMILAR_APPS_FILE = Path(__file__).parent / "similar_apps.jsonl"


@cache
def similar_app_ids() -> dict[str, tuple[str, ...]]:
    """Return the ids of the apps most like each app, closest first."""
    with SIMILAR_APPS_FILE.open("rb") as lines:
        return {app_id: tuple(similar) for app_id, similar in map(json.loads, lines)}
