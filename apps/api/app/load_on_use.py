"""Load a module when something first uses it, not when the module naming it is imported.

A server holds every module it has imported, and most of ours serve one feature: loading all of
them at start-up kept about 230 MB that a working day never touched. app.main switches this
on before anything else; a test or a script still imports everything up front.
"""

from collections.abc import Callable
import sys
from typing import Protocol, cast

#: Libraries whose own modules wait too: generated clients, a class for every request and reply.
WAITING_LIBRARIES = ("composio_client", "e2b", "google.genai", "mcp", "openai", "workos")

#: Imported for what importing them does: register a hook, a metric or a table, or patch a library.
IMPORTED_FOR_EFFECT = (
    "app.db.migrations",
    "app.db.tables",
    "app.patches",
    "app.services.composio.hooks",
    "app.services.latency_metrics",
    "app.services.storage.metrics",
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


def waits(importing: str | None, imported: str, _names: tuple[str, ...] | None) -> bool:
    """Return whether an import may wait for its first use; importing is None in code with no module, as an email template's."""
    if importing is None:
        return False
    if _within(importing, WAITING_LIBRARIES):
        return True
    if not _within(importing, ("app", "shared")):
        return False
    if _within(importing, IMPORTED_FOR_EFFECT) or _within(imported, IMPORTED_FOR_EFFECT):
        return False
    # A package's __init__ imports its modules to have them loaded, or to re-export what they define.
    return not hasattr(sys.modules.get(importing), "__path__")


def switch_on() -> None:
    """Make every later import in this process that may wait do so."""
    interpreter.set_lazy_imports_filter(waits)
    interpreter.set_lazy_imports("all")
