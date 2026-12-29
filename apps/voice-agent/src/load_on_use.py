"""Load a module when something first uses it, not when the module naming it is imported.

livekit-agents eagerly imports noise cancellation (~160 MB of BVC weights), OpenTelemetry
(~42 MB), OpenAI (~21 MB), and PyAV/FFmpeg (~13 MB) even while the worker sits idle waiting
for a call. Switching this on in __main__ before importing src.agent keeps idle memory under
100 MB; tests still import everything up front.
"""

from collections.abc import Callable
import sys
from typing import Protocol, cast

#: Third-party libraries whose internal imports wait until a call actually needs them.
WAITING_LIBRARIES = (
    "aiohttp",
    "av",
    "google",
    "livekit.agents",
    "livekit.plugins",
    "numpy",
    "openai",
    "opentelemetry",
    "pydantic",
)

#: Our own packages whose modules defer their imports until first use.
OWN_PACKAGES = ("src", "shared")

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
    """Return whether an import may wait for its first use."""
    del imported, names
    if importing is None:
        return False
    if _within(importing, WAITING_LIBRARIES):
        return True
    if not _within(importing, OWN_PACKAGES):
        return False
    # A package's __init__ imports its submodules to register or re-export them.
    return not hasattr(sys.modules.get(importing), "__path__")


def switch_on() -> None:
    """Make every later import in this process that may wait do so."""
    interpreter.set_lazy_imports_filter(waits)
    interpreter.set_lazy_imports("all")
