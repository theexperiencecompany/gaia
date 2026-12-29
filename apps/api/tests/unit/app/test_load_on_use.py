"""Which imports the server lets wait for their first use."""

import importlib
from unittest.mock import MagicMock, call

import pytest

from app import load_on_use
from app.load_on_use import waits


@pytest.mark.unit
@pytest.mark.parametrize(
    ("importing", "imported", "expected"),
    [
        ("app.worker", "app.db.redis", True),
        ("shared.py.wide_events", "loguru", True),
        ("openai.types", "openai.types.chat", True),
        ("openai_like.client", "httpx", False),
        ("sqlalchemy.orm", "sqlalchemy.sql", False),
        ("application.main", "app.db.redis", False),
        ("app.patches.openai_cache_write_patch", "openai", False),
        ("app.core.app_factory", "app.services.latency_metrics", False),
        ("app.core.app_factory", "app.services.latency_metrics_view", True),
        # A package's own __init__ imports what it wants loaded.
        ("app.embeddings", "app.embeddings.engine", False),
        ("", "app.db.redis", False),
        # Code run with no module of its own, as Jinja runs a compiled email template.
        (None, "jinja2.runtime", False),
    ],
)
def test_which_imports_wait(importing: str | None, imported: str, expected: bool) -> None:
    importlib.import_module("app.embeddings")  # the package the last case but one asks about

    assert waits(importing, imported, None) is expected


@pytest.mark.unit
def test_switching_it_on_applies_the_rule_to_every_import(monkeypatch: pytest.MonkeyPatch) -> None:
    interpreter = MagicMock()
    monkeypatch.setattr(load_on_use, "interpreter", interpreter)

    load_on_use.switch_on()

    assert interpreter.mock_calls == [
        call.set_lazy_imports_filter(waits),
        call.set_lazy_imports("all"),
    ]
