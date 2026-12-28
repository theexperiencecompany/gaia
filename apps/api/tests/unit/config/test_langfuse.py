"""The Langfuse export budget, which is the whole of this module's tuning."""

import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

from langfuse import Langfuse
import pytest

from app.config import langfuse as langfuse_config
from app.config.langfuse import (
    LANGFUSE_EXPORT_TIMEOUT_SECONDS,
    LANGFUSE_FLUSH_AT,
    LANGFUSE_FLUSH_AT_ENV,
    SDK_QUEUE_ENV,
)
from app.config.langfuse_export import MAX_WAITING_SPANS


def test_the_export_budget_fits_the_collector() -> None:
    """Five seconds was shared by serialization and six retries; 128 spans reached 16MB."""
    assert LANGFUSE_EXPORT_TIMEOUT_SECONDS == 10
    assert LANGFUSE_FLUSH_AT == 32


def test_the_batch_size_is_set_through_the_variable_the_sdk_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The SDK ignores flush_at when the env var is unset, so the variable is the real knob."""
    monkeypatch.setattr(os, "environ", dict(os.environ))
    os.environ.pop(LANGFUSE_FLUSH_AT_ENV, None)

    langfuse_config._configure_export_env()

    assert os.environ[LANGFUSE_FLUSH_AT_ENV] == "32"


def test_the_sdk_queue_holds_every_span_the_backlog_admits(monkeypatch: pytest.MonkeyPatch) -> None:
    """A smaller one evicts spans unseen, and the backlog's room for them never comes back."""
    monkeypatch.setattr(os, "environ", {**os.environ, SDK_QUEUE_ENV: "64"})

    langfuse_config._configure_export_env()

    assert int(os.environ[SDK_QUEUE_ENV]) > MAX_WAITING_SPANS


def test_the_client_is_initialized_before_a_handler_is_built(monkeypatch) -> None:
    """The handler resolves the singleton by key; building one first would take SDK defaults."""
    calls: list[str] = []
    monkeypatch.setattr(langfuse_config, "langfuse_configured", lambda: True)
    monkeypatch.setattr(
        langfuse_config, "providers", SimpleNamespace(get=lambda name: calls.append(name))
    )
    monkeypatch.setattr(langfuse_config, "CallbackHandler", lambda: calls.append("handler"))

    langfuse_config.build_langfuse_callback()

    assert calls == ["langfuse", "handler"]


def test_a_seeded_callback_pins_the_trace(monkeypatch) -> None:
    """The seed becomes the trace context: the only pin langfuse 4.6.1 honors."""
    seen: dict[str, object] = {}
    monkeypatch.setattr(langfuse_config, "langfuse_configured", lambda: True)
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
    monkeypatch.setattr(langfuse_config, "langfuse_configured", lambda: True)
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


@pytest.mark.parametrize("has_client", [True, False])
def test_a_finish_is_recorded_only_when_there_is_a_client(
    has_client: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = MagicMock()
    get = MagicMock(return_value=client if has_client else None)
    log = MagicMock()
    monkeypatch.setattr(langfuse_config, "langfuse_configured", lambda: True)
    monkeypatch.setattr(langfuse_config, "providers", SimpleNamespace(get=get))
    monkeypatch.setattr(langfuse_config, "log", log)

    langfuse_config.emit_finish_observation(outcome="done", refused=False, agent_name="executor")

    get.assert_called_once_with("langfuse")
    log.warning.assert_not_called()
    if has_client:
        assert client.start_observation.call_args.kwargs["name"] == "finish_task"
        client.start_observation.return_value.end.assert_called_once_with()


def test_a_finish_reaches_the_client_the_provider_built(monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression: the provider handed back True, so every finish span died on an AttributeError."""
    client = MagicMock()
    loader = langfuse_config.init_langfuse()
    monkeypatch.setattr(loader, "loader_func", lambda: client)
    monkeypatch.setattr(loader, "required_keys", [])
    monkeypatch.setattr(loader, "_instance", None)
    monkeypatch.setattr(langfuse_config, "langfuse_configured", lambda: True)
    monkeypatch.setattr(
        langfuse_config, "providers", SimpleNamespace(get=lambda _name: loader.get())
    )

    langfuse_config.emit_finish_observation(outcome="done", refused=False, agent_name="executor")

    client.start_observation.return_value.end.assert_called_once_with()


@pytest.mark.regression
def test_the_app_sends_through_its_own_client_not_a_librarys(tmp_path: Path) -> None:
    """mcp_use built a client on import, and the SDK keeps the first per key, so ours was ignored."""
    boot = tmp_path / "boot.py"
    boot.write_text(
        """
import tests.offline_env
import os
os.environ.update(LANGFUSE_HOST="http://127.0.0.1:9", LANGFUSE_PUBLIC_KEY="pk", LANGFUSE_SECRET_KEY="sk")
import app.services.mcp.mcp_client
from langfuse._client.resource_manager import LangfuseResourceManager as clients
from app.config.langfuse import build_langfuse_callback, init_langfuse
assert "mcp_use" in __import__("sys").modules
init_langfuse()
build_langfuse_callback()
print("exporter:", type(clients._instances["pk"].span_exporter).__name__, flush=True)
os._exit(0)
"""
    )
    ran = subprocess.run(
        [sys.executable, str(boot)],
        env={**os.environ, "PYTHONPATH": str(Path(__file__).parents[3])},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert "exporter: SlimSpanExporter" in ran.stdout, ran.stderr[-2000:]


@pytest.mark.parametrize(
    ("ours", "room", "exported"),
    [(True, True, True), (True, False, False), (False, True, False)],
    ids=["one of ours with room", "the backlog is full", "another library's"],
)
def test_a_span_is_sent_only_when_it_is_ours_and_the_backlog_has_room(
    monkeypatch: pytest.MonkeyPatch, ours: bool, room: bool, exported: bool
) -> None:
    span, client, backlog = MagicMock(), MagicMock(), MagicMock()
    backlog.admit.side_effect = {span: room}.__getitem__
    # The provider sets some of the SDK's variables; this puts the environment back.
    monkeypatch.setattr(os, "environ", dict(os.environ))
    monkeypatch.setattr(langfuse_config, "Langfuse", client)
    monkeypatch.setattr(langfuse_config, "TraceBacklog", lambda: backlog)
    monkeypatch.setattr(langfuse_config, "is_default_export_span", {span: ours}.__getitem__)
    monkeypatch.setattr(
        langfuse_config,
        "settings",
        SimpleNamespace(
            LANGFUSE_HOST="http://127.0.0.1:9",
            LANGFUSE_PUBLIC_KEY="pk",
            LANGFUSE_SECRET_KEY="sk",
            ENV="test",
        ),
    )

    langfuse_config.init_langfuse().loader_func()

    assert client.call_args.kwargs["should_export_span"](span) is exported
