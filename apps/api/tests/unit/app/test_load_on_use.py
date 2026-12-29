"""Which imports the server lets wait for their first use."""

import importlib
from unittest.mock import MagicMock, call

import pytest

from app import load_on_use
from app.load_on_use import waits


@pytest.mark.unit
@pytest.mark.parametrize(
    ("importing", "imported", "names", "expected"),
    [
        ("app.worker", "app.db.redis", None, True),
        ("shared.py.wide_events", "loguru", None, True),
        ("openai.types", "openai.types.chat", None, True),
        ("openai_like.client", "httpx", None, False),
        ("sqlalchemy.orm", "sqlalchemy.sql", None, False),
        ("application.main", "app.db.redis", None, False),
        ("app.patches.openai_cache_write_patch", "openai", None, False),
        ("app.core.app_factory", "app.db.tables", None, False),
        ("app.core.app_factory", "app.db.tables_view", None, True),
        # A package's own __init__ imports what it wants loaded.
        ("app.embeddings", "app.embeddings.engine", None, False),
        ("", "app.db.redis", None, False),
        # from app.db import tables names the module second.
        ("app.core.app_factory", "app.db", ("tables",), False),
        ("app.core.app_factory", "app.db", ("tables_view",), True),
        # Code run with no module of its own, as Jinja runs a compiled email template.
        (None, "jinja2.runtime", None, False),
    ],
)
def test_which_imports_wait(
    importing: str | None, imported: str, names: tuple[str, ...] | None, expected: bool
) -> None:
    importlib.import_module("app.embeddings")  # the package the last case but one asks about

    assert waits(importing, imported, names) is expected


@pytest.mark.unit
def test_switching_it_on_applies_the_rule_to_every_import(monkeypatch: pytest.MonkeyPatch) -> None:
    interpreter = MagicMock()
    monkeypatch.setattr(load_on_use, "interpreter", interpreter)

    load_on_use.switch_on()

    assert interpreter.mock_calls == [
        call.set_lazy_imports_filter(waits),
        call.set_lazy_imports("all"),
    ]


@pytest.mark.unit
def test_every_metric_module_is_loaded(monkeypatch: pytest.MonkeyPatch) -> None:
    loader = MagicMock()
    monkeypatch.setattr(load_on_use, "importlib", loader)

    load_on_use.load_metrics()

    assert loader.mock_calls == [call.import_module(name) for name in load_on_use.METRIC_MODULES]
