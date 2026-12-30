"""Post-import hook that applies each third-party patch only when its library is imported.

Eagerly importing all patches at server start dragged Composio, OpenAI, OpenRouter,
LangChain, LangSmith and OpenTelemetry (~110 MB, ~1,570 modules) into memory before
FastAPI even mounted its routes. Registering a lightweight stdlib meta-path finder
installs each patch the instant its target module executes — or immediately if that
target is already in sys.modules.
"""

from collections.abc import Callable, Mapping, Sequence
import importlib
from importlib.abc import Loader, MetaPathFinder
from importlib.machinery import ModuleSpec
import sys
from types import ModuleType
from typing import Protocol, cast, override

PatchSpec = tuple[str, bool]


class _ApplicablePatch(Protocol):
    """A patch module that exposes an explicit apply() function."""

    def apply(self) -> None:
        """Apply the patch to its target module."""


#: Upstream module -> ((patch_module, call_apply), ...).
#: call_apply is True for modules whose apply() is invoked explicitly rather than at import time.
PATCH_TARGETS: Mapping[str, tuple[PatchSpec, ...]] = {
    "composio.core.models.custom_tools": (
        ("app.patches.composio_custom_tool_patch", False),
        ("app.patches.composio_custom_tool_schema_patch", False),
        ("app.patches.composio_custom_tool_input_patch", True),
    ),
    "composio.utils.shared": (("app.patches.composio_langchain_patch", False),),
    # Hook the leaf module after messages + generation + _merge are all initialized (hooking
    # _merge directly fires mid-import of langchain_core.outputs.generation).
    "langchain_core.outputs.chat_generation": (
        ("app.patches.langchain_merge_dicts_model_name_patch", False),
    ),
    "langchain_openai.chat_models.base": (
        ("app.patches.openai_cache_write_patch", True),
        ("app.patches.openai_reasoning_done_patch", True),
    ),
    "langchain_openrouter.chat_models": (
        ("app.patches.openrouter_cumulative_usage_patch", False),
        ("app.patches.openrouter_provider_name_patch", True),
        ("app.patches.openrouter_tool_multimodal_patch", False),
    ),
    "openrouter.components.chatstreamchoice": (
        ("app.patches.openrouter_stream_finish_reason_patch", True),
    ),
}


def _apply_specs(specs: Sequence[PatchSpec]) -> None:
    """Import each patch module and run its explicit apply() when required."""
    for module_name, call_apply in specs:
        module = importlib.import_module(module_name)
        if call_apply:
            cast(_ApplicablePatch, cast(object, module)).apply()


class _PatchLoader(Loader):
    """Wrap a target module's real loader to run its patches right after exec_module."""

    def __init__(self, wrapped: Loader, on_loaded: Callable[[], None]) -> None:
        self._wrapped = wrapped
        self._on_loaded = on_loaded

    @override
    def create_module(self, spec: ModuleSpec) -> ModuleType | None:
        return self._wrapped.create_module(spec)

    @override
    def exec_module(self, module: ModuleType) -> None:
        self._wrapped.exec_module(module)
        self._on_loaded()


class _PatchFinder(MetaPathFinder):
    """Intercept the first import of each patched upstream module and apply its patches."""

    def __init__(self, pending: dict[str, tuple[PatchSpec, ...]]) -> None:
        self._pending = pending
        self._in_flight: set[str] = set()

    def _finish_target(self, fullname: str) -> None:
        specs = self._pending.pop(fullname, None)
        if not self._pending and self in sys.meta_path:
            sys.meta_path.remove(self)
        if specs is not None:
            _apply_specs(specs)

    @override
    def find_spec(
        self,
        fullname: str,
        path: Sequence[str] | None,
        target: ModuleType | None = None,
    ) -> ModuleSpec | None:
        if fullname not in self._pending or fullname in self._in_flight:
            return None
        self._in_flight.add(fullname)
        try:
            for finder in list(sys.meta_path):
                if finder is self:
                    continue
                spec = finder.find_spec(fullname, path, target)
                if spec is not None and spec.loader is not None:
                    spec.loader = _PatchLoader(
                        spec.loader, lambda name=fullname: self._finish_target(name)
                    )
                    return spec
            return None
        finally:
            self._in_flight.discard(fullname)


def install(targets: Mapping[str, tuple[PatchSpec, ...]] = PATCH_TARGETS) -> None:
    """Ensure every target in targets is patched now (if already loaded) or upon first import."""
    for existing in sys.meta_path:
        if isinstance(existing, _PatchFinder):
            # Apply any targets that finished importing since an earlier install.
            for fullname in list(existing._pending):
                if fullname in sys.modules:
                    existing._finish_target(fullname)
            return

    pending: dict[str, tuple[PatchSpec, ...]] = {}
    ready: list[tuple[PatchSpec, ...]] = []
    for fullname, specs in targets.items():
        if fullname in sys.modules:
            ready.append(specs)
        else:
            pending[fullname] = specs

    if pending:
        sys.meta_path.insert(0, _PatchFinder(pending))

    for specs in ready:
        _apply_specs(specs)
