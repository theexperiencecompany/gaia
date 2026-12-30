"""Pick the apps each app's marketplace page links as similar, and write them to app/config/similar_apps.jsonl.

Apps are compared by what they do: their description, page intro and example jobs, embedded by a
small local model. Names are left out, because "LeadIQ" reads as close to any app about leads.
Run it after adding, removing or rewriting apps (about two minutes of CPU, no key needed):

    cd apps/api && GAIA_EMBEDDING_MODEL=BAAI/bge-small-en-v1.5 uv run python -m scripts.build_similar_apps
"""

import json
import re

import numpy as np

from app.config.oauth_config import all_integrations
from app.config.similar_apps import SIMILAR_APPS_FILE
from app.constants.memory import LOCAL_EMBEDDING_MODEL
from app.embeddings.local import embed_local_sync
from app.models.integration_models import CatalogueApp
from app.services.integrations.catalogue_sync import catalogue_apps

MODEL = "BAAI/bge-small-en-v1.5"
LINKS_PER_APP = 6
# Below this two apps share little; the closest few are shown whatever they score.
LOWEST_SCORE = 0.78
FEWEST_LINKS = 3
# Search engines treat a page one other page links to as nearly unreachable.
LINKS_TO_EACH_APP = 2
EXAMPLE_JOBS = 4
SAME_CATEGORY_BONUS = 0.05
# Built-in apps have one plain line each, which reads much like every other built-in's.
BUILT_IN_CATEGORY_BONUS = 0.12
BUILT_IN_ELSEWHERE_PENALTY = 0.08


def what_it_does(app: CatalogueApp) -> str:
    """Return the app's own words about its job, with its name and GAIA's taken out."""
    page = app.content
    intro = re.split(r"(?<=[.]) ", (page.intro if page else None) or "")[0]
    jobs = ". ".join((page.use_cases if page else [])[:EXAMPLE_JOBS])
    text = f"{app.description}. {intro} {jobs}"
    for name in (app.name, app.name.removesuffix(" MCP"), "GAIA"):
        text = re.sub(re.escape(name), "it", text, flags=re.IGNORECASE)
    return text


def name_key(app: CatalogueApp) -> str:
    """Return the name's letters and digits, so one company's app and MCP server read as one."""
    return re.sub(r"[^a-z0-9]", "", app.name.lower()).removesuffix("mcp")


def closest(scores: np.ndarray, keys: list[str]) -> list[list[int]]:
    """Return each app's best matches, one per name, never itself and never one with no page (scored -1)."""
    picks: list[list[int]] = []
    for app, row in enumerate(scores):
        seen, mine = {keys[app]}, []
        for other in np.argsort(-row):
            if row[other] < 0 or (row[other] < LOWEST_SCORE and len(mine) >= FEWEST_LINKS):
                break
            if keys[other] not in seen:
                seen.add(keys[other])
                mine.append(int(other))
            if len(mine) == LINKS_PER_APP:
                break
        picks.append(mine)
    return picks


def link_everyone(
    picks: list[list[int]], scores: np.ndarray, keys: list[str], has_page: list[bool]
) -> None:
    """Give an app too few pages link a place on the pages closest to it: a free one, or one from an app that can spare it."""
    linked = [0] * len(picks)
    for app, mine in enumerate(picks):
        for other in mine:
            linked[other] += has_page[app]
    for app in range(len(picks)):
        for host in np.argsort(-scores[app]):
            if not has_page[app] or linked[app] >= LINKS_TO_EACH_APP:
                break
            mine = picks[host]
            if keys[app] in {keys[host], *(keys[other] for other in mine)}:
                continue
            if len(mine) == LINKS_PER_APP:
                spare = next((o for o in reversed(mine) if linked[o] > LINKS_TO_EACH_APP), None)
                if spare is None:
                    continue
                mine.remove(spare)
                linked[spare] -= 1
            mine.append(app)
            linked[app] += 1


def main() -> None:
    if LOCAL_EMBEDDING_MODEL.name != MODEL:
        raise SystemExit(
            f"Run with GAIA_EMBEDDING_MODEL={MODEL}: LOWEST_SCORE is set for that model."
        )
    built_in = {i.id for i in all_integrations()}
    internal = {i.id for i in all_integrations() if i.managed_by == "internal"}
    apps = [app for app in catalogue_apps() if app.integration_id not in internal]
    vectors = np.array(embed_local_sync([what_it_does(app) for app in apps]))
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    categories = np.array([app.category for app in apps])
    is_built_in = np.array([app.integration_id in built_in for app in apps])
    same_category = categories[:, None] == categories
    scores = vectors @ vectors.T + SAME_CATEGORY_BONUS * same_category
    scores[is_built_in] += (BUILT_IN_CATEGORY_BONUS - SAME_CATEGORY_BONUS) * same_category[
        is_built_in
    ]
    scores[:, is_built_in] -= BUILT_IN_ELSEWHERE_PENALTY * ~same_category[:, is_built_in]
    # An app nobody wrote a page for is kept out of search, so no page links it.
    has_page = [app.content is not None or app.integration_id in built_in for app in apps]
    scores[:, ~np.array(has_page)] = -1
    keys = [name_key(app) for app in apps]
    picks = closest(scores, keys)
    link_everyone(picks, scores, keys, has_page)
    ids = [app.integration_id for app in apps]
    lines = sorted(json.dumps([ids[a], [ids[b] for b in mine]]) for a, mine in enumerate(picks))
    SIMILAR_APPS_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{len(lines)} apps written to {SIMILAR_APPS_FILE}")


if __name__ == "__main__":
    main()
