"""Every app with a marketplace page links similar ones and is linked by at least two others."""

from collections import Counter
import json
from pathlib import Path

import pytest

from app.config import similar_apps
from app.config.oauth_config import OAUTH_INTEGRATIONS
from app.config.similar_apps import similar_app_ids
from app.services.integrations.catalogue_sync import catalogue_apps

RERUN = "run scripts/build_similar_apps.py after adding, removing or rewriting apps"


def test_every_page_links_similar_pages_and_is_linked_by_two() -> None:
    internal = {i.id for i in OAUTH_INTEGRATIONS if i.managed_by == "internal"}
    built_in = {i.id for i in OAUTH_INTEGRATIONS} - internal
    apps = {a.integration_id: a for a in catalogue_apps() if a.integration_id not in internal}
    pages = {i for i, app in apps.items() if app.content is not None or i in built_in}
    similar = similar_app_ids()
    links_in = Counter(to for page in pages for to in similar.get(page, ()))

    assert set(similar) == set(apps), RERUN
    assert {to for tos in similar.values() for to in tos} <= pages, RERUN
    assert [i for i, tos in similar.items() if i in tos or not 3 <= len(set(tos)) <= 6] == []
    assert [i for i in pages if links_in[i] < 2] == []


def test_a_line_is_one_app_and_its_matches_in_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tmp_path / "similar.jsonl"
    file.write_text(json.dumps(["a", ["c", "b"]]) + "\n", encoding="utf-8")
    monkeypatch.setattr(similar_apps, "SIMILAR_APPS_FILE", file)

    similar_app_ids.cache_clear()
    try:
        assert similar_app_ids() == {"a": ("c", "b")}
    finally:
        similar_app_ids.cache_clear()
