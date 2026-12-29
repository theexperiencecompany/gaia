"""Load a module when something first uses it, not when the module naming it is imported.

A server holds every module it has imported, and most of ours serve one feature: loading all of
them at start-up kept about 230 MB that a working day never touched. app.main switches this
on before anything else; a test or a script still imports everything up front.
"""

from collections.abc import Callable
import importlib
import sys
from typing import Protocol, cast

#: Libraries whose own modules wait too: generated clients, a class for every request and reply.
WAITING_LIBRARIES = ("composio_client", "e2b", "google.genai", "mcp", "openai", "workos")

#: Imported for what importing them does: register a hook or a table, or patch a library.
IMPORTED_FOR_EFFECT = (
    "app.db.migrations",
    "app.db.tables",
    "app.patches",
    "app.services.composio.hooks",
)

#: Define metrics, which must read zero from start-up: an alert misses the first failure of one that appears with it.
METRIC_MODULES = (
    "app.agents.llm.metrics",
    "app.agents.tools.execute.dispatch",
    "app.api.v1.middleware.internal_caller_metrics",
    "app.db.metrics",
    "app.memory.metrics",
    "app.services.account_deletion.metrics",
    "app.services.briefing.metrics",
    "app.services.briefing.scouts.metrics",
    "app.services.composio.webhook_metrics",
    "app.services.connectors.limits",
    "app.services.conversation.metrics",
    "app.services.conversation.stream_metrics",
    "app.services.latency_metrics",
    "app.services.links.metrics",
    "app.services.oauth.metrics",
    "app.services.outbox.metrics",
    "app.services.payments.webhook_metrics",
    "app.services.sandbox.script_run",
    "app.services.scheduler_metrics",
    "app.services.storage.metrics",
    "app.services.workflow.playbook.metrics",
    "app.workers.metrics",
)


ImportRule = Callable[[str | None, str, tuple[str, ...] | None], bool]


class LazyImports(Protocol):
    """The switches Python 3.15 added to sys, which the type checker does not know yet."""

    def set_lazy_imports_filter(self, rule: ImportRule | None, /) -> None:
        """Ask rule about each import that could wait."""

    def set_lazy_imports(self, mode: str, /) -> None:
        """Let every import wait ("all"), or only those written so ("normal")."""


interpreter = cast(LazyImports, cast(object, sys))


def _within(module: str, packages: tuple[str, ...]) -> bool:
    return any(module == package or module.startswith(f"{package}.") for package in packages)


def waits(importing: str | None, imported: str, names: tuple[str, ...] | None) -> bool:
    """Return whether an import may wait for its first use; importing is None in code with no module, as an email template's."""
    if importing is None:
        return False
    if _within(importing, WAITING_LIBRARIES):
        return True
    if not _within(importing, ("app", "shared")):
        return False
    # from app.db import tables names the module second.
    loads = (importing, imported, *(f"{imported}.{name}" for name in names or ()))
    if any(_within(module, IMPORTED_FOR_EFFECT) for module in loads):
        return False
    # A package's __init__ imports its modules to have them loaded, or to re-export what they define.
    return not hasattr(sys.modules.get(importing), "__path__")


def load_metrics() -> None:
    """Load every module that defines a metric, whatever its feature is waiting for."""
    for module in METRIC_MODULES:
        importlib.import_module(module)


def switch_on() -> None:
    """Make every later import in this process that may wait do so."""
    interpreter.set_lazy_imports_filter(waits)
    interpreter.set_lazy_imports("all")
