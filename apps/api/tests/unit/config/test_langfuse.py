"""The Langfuse export budget, which is the whole of this module's tuning."""

import os
from types import SimpleNamespace

from langfuse import Langfuse
import pytest

from app.config import langfuse as langfuse_config
from app.config.langfuse import (
    LANGFUSE_EXPORT_TIMEOUT_SECONDS,
    LANGFUSE_FLUSH_AT,
    LANGFUSE_FLUSH_AT_ENV,
)


def test_the_export_budget_fits_the_collector() -> None:
    """Five seconds was shared by serialization and six retries; 128 spans reached 16MB."""
    assert LANGFUSE_EXPORT_TIMEOUT_SECONDS == 10
    assert LANGFUSE_FLUSH_AT == 32


def test_the_batch_size_is_set_through_the_variable_the_sdk_reads(monkeypatch) -> None:
    """The SDK ignores flush_at when the env var is unset, so the variable is the real knob."""
    monkeypatch.delenv(LANGFUSE_FLUSH_AT_ENV, raising=False)
    try:
        langfuse_config._configure_export_env()

        assert os.environ[LANGFUSE_FLUSH_AT_ENV] == "32"
    finally:
        os.environ.pop(LANGFUSE_FLUSH_AT_ENV, None)


def test_the_client_is_initialized_before_a_handler_is_built(monkeypatch) -> None:
    """The handler resolves the singleton by key; building one first would take SDK defaults."""
    calls: list[str] = []
    monkeypatch.setattr(langfuse_config, "_langfuse_configured", lambda: True)
    monkeypatch.setattr(
        langfuse_config, "providers", SimpleNamespace(get=lambda name: calls.append(name))
    )
    monkeypatch.setattr(langfuse_config, "CallbackHandler", lambda: calls.append("handler"))

    langfuse_config.build_langfuse_callback()

    assert calls == ["langfuse", "handler"]


def test_a_seeded_callback_pins_the_trace(monkeypatch) -> None:
    """The seed becomes the trace context: the only pin langfuse 4.6.1 honors."""
    seen: dict[str, object] = {}
    monkeypatch.setattr(langfuse_config, "_langfuse_configured", lambda: True)
    monkeypatch.setattr(langfuse_config, "providers", SimpleNamespace(get=lambda name: None))

    class _Handler:
        def __init__(self, trace_context=None) -> None:
            seen["trace_context"] = trace_context

    monkeypatch.setattr(langfuse_config, "CallbackHandler", _Handler)

    langfuse_config.build_langfuse_callback("seed-1")

    assert seen["trace_context"] == {"trace_id": Langfuse.create_trace_id(seed="seed-1")}


@pytest.mark.regression
def test_a_seeded_callback_reuses_one_handler_per_trace(monkeypatch) -> None:
    """Nested graphs inherit the parent callback and pass their own; one shared instance dedupes both."""
    built: list[dict[str, object] | None] = []
    monkeypatch.setattr(langfuse_config, "_langfuse_configured", lambda: True)
    monkeypatch.setattr(langfuse_config, "providers", SimpleNamespace(get=lambda name: None))

    class _Handler:
        def __init__(self, trace_context=None) -> None:
            built.append(trace_context)

    monkeypatch.setattr(langfuse_config, "CallbackHandler", _Handler)

    first = langfuse_config.build_langfuse_callback("shared-seed")
    second = langfuse_config.build_langfuse_callback("shared-seed")
    other = langfuse_config.build_langfuse_callback("other-seed")

    assert first is second
    assert first is not other
    assert len(built) == 2
