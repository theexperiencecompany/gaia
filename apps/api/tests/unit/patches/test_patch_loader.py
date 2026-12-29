"""Tests for app.patches.loader: lazy post-import patching without eager SDK imports."""

from __future__ import annotations

from collections.abc import Sequence
import importlib
from importlib.abc import Loader, MetaPathFinder
from importlib.machinery import ModuleSpec
from pathlib import Path
import sys
import types
from typing import override

import pytest

from app.patches.loader import PATCH_TARGETS, _PatchFinder, _PatchLoader, install


class _FakeTargetModule(types.ModuleType):
    """Typed synthetic module for testing eager patch application."""

    VALUE: str = "unpatched"


class _RecordingLoader(Loader):
    """Loader stub that records create_module / exec_module arguments."""

    def __init__(self, created: types.ModuleType | None = None) -> None:
        self.created = created
        self.create_specs: list[ModuleSpec] = []
        self.executed: list[types.ModuleType] = []

    @override
    def create_module(self, spec: ModuleSpec) -> types.ModuleType | None:
        self.create_specs.append(spec)
        return self.created

    @override
    def exec_module(self, module: types.ModuleType) -> None:
        self.executed.append(module)


class _ReentrantFinder(MetaPathFinder):
    """Downstream finder that records forwarded arguments and exercises re-entrant find_spec."""

    def __init__(self, target_name: str, patch_finder: _PatchFinder, loader: Loader) -> None:
        self.target_name = target_name
        self.patch_finder = patch_finder
        self.loader = loader
        self.calls: list[tuple[str, Sequence[str] | None, types.ModuleType | None]] = []
        self.reentrant_results: list[ModuleSpec | None] = []

    @override
    def find_spec(
        self,
        fullname: str,
        path: Sequence[str] | None,
        target: types.ModuleType | None = None,
    ) -> ModuleSpec | None:
        if fullname != self.target_name:
            return None
        self.calls.append((fullname, path, target))
        # Re-entering the patch finder for the same fullname must return None immediately.
        self.reentrant_results.append(self.patch_finder.find_spec(fullname, path, target))
        return ModuleSpec(fullname, self.loader)


def _remove_patch_finders() -> list[_PatchFinder]:
    removed = [f for f in sys.meta_path if isinstance(f, _PatchFinder)]
    for finder in removed:
        sys.meta_path.remove(finder)
    return removed


@pytest.mark.unit
def test_install_patches_target_lazily_on_first_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A target not yet in sys.modules is not imported at install(), and is patched when imported."""
    target_name = "_gaia_test_lazy_patch_target"
    patch_name = "_gaia_test_lazy_patch_impl"
    (tmp_path / f"{target_name}.py").write_text("VALUE = 'unpatched'\n", encoding="utf-8")
    (tmp_path / f"{patch_name}.py").write_text(
        f"import {target_name}\n"
        f"CALLS = 0\n"
        f"def apply():\n"
        f"    global CALLS\n"
        f"    CALLS += 1\n"
        f"    {target_name}.VALUE = 'patched'\n",
        encoding="utf-8",
    )

    monkeypatch.syspath_prepend(str(tmp_path))
    saved_finders = _remove_patch_finders()
    try:
        install({target_name: ((patch_name, True),)})
        # Finder must sit at index 0 so it intercepts before Python's PathFinder.
        assert isinstance(sys.meta_path[0], _PatchFinder)
        # Neither target nor patch loaded during install().
        assert target_name not in sys.modules
        assert patch_name not in sys.modules

        loaded = importlib.import_module(target_name)
        assert loaded.VALUE == "patched"
        assert sys.modules[patch_name].CALLS == 1
        # Finder cleans itself out once all pending targets have been applied.
        assert not any(isinstance(f, _PatchFinder) for f in sys.meta_path)
    finally:
        sys.modules.pop(target_name, None)
        sys.modules.pop(patch_name, None)
        _remove_patch_finders()
        for finder in reversed(saved_finders):
            sys.meta_path.insert(0, finder)


@pytest.mark.unit
def test_install_patches_already_imported_target_immediately(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When a target is already in sys.modules, install() applies its patch right away."""
    target_name = "_gaia_test_eager_patch_target"
    patch_name = "_gaia_test_eager_patch_impl"
    target_mod = _FakeTargetModule(target_name)
    (tmp_path / f"{patch_name}.py").write_text(
        f"import sys\nsys.modules[{target_name!r}].VALUE = 'patched_on_import'\n",
        encoding="utf-8",
    )

    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setitem(sys.modules, target_name, target_mod)
    saved_finders = _remove_patch_finders()
    try:
        install({target_name: ((patch_name, False),)})
        assert target_mod.VALUE == "patched_on_import"
        assert not any(isinstance(f, _PatchFinder) for f in sys.meta_path)
    finally:
        sys.modules.pop(patch_name, None)
        _remove_patch_finders()
        for finder in reversed(saved_finders):
            sys.meta_path.insert(0, finder)


@pytest.mark.unit
def test_second_install_is_idempotent_and_patches_only_loaded_targets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Calling install() again never duplicates the finder and only patches loaded targets."""
    target_a = "_gaia_test_idempotent_a"
    target_b = "_gaia_test_idempotent_b"
    patch_a = "_gaia_test_idempotent_pa"
    patch_b = "_gaia_test_idempotent_pb"
    (tmp_path / f"{patch_a}.py").write_text(
        f"import sys\nsys.modules[{target_a!r}].VALUE = 'patched_a'\n", encoding="utf-8"
    )
    (tmp_path / f"{patch_b}.py").write_text(
        "raise AssertionError('unloaded target_b must not be patched during second install')\n",
        encoding="utf-8",
    )

    monkeypatch.syspath_prepend(str(tmp_path))
    saved_finders = _remove_patch_finders()
    try:
        targets = {target_a: ((patch_a, False),), target_b: ((patch_b, False),)}
        install(targets)
        assert sum(isinstance(f, _PatchFinder) for f in sys.meta_path) == 1

        # Simulate target_a appearing directly in sys.modules while target_b stays unloaded.
        mod_a = _FakeTargetModule(target_a)
        monkeypatch.setitem(sys.modules, target_a, mod_a)
        install(targets)

        assert sum(isinstance(f, _PatchFinder) for f in sys.meta_path) == 1
        assert mod_a.VALUE == "patched_a"
        assert patch_b not in sys.modules
    finally:
        sys.modules.pop(patch_a, None)
        sys.modules.pop(patch_b, None)
        _remove_patch_finders()
        for finder in reversed(saved_finders):
            sys.meta_path.insert(0, finder)


@pytest.mark.unit
def test_patch_loader_and_finder_forward_arguments_and_guard_reentrancy() -> None:
    """create_module forwards spec; find_spec forwards path/target, guards re-entry, and clears in_flight."""
    sentinel_mod = _FakeTargetModule("_gaia_sentinel")
    recording_loader = _RecordingLoader(created=sentinel_mod)
    spec = ModuleSpec("_gaia_sentinel", recording_loader)

    wrapper = _PatchLoader(recording_loader, lambda: None)
    assert wrapper.create_module(spec) is sentinel_mod
    assert recording_loader.create_specs == [spec]

    target_name = "_gaia_reentrant_target"
    patch_finder = _PatchFinder({target_name: ()})
    # Calling _finish_target for an unknown/already-finished target is a safe no-op.
    patch_finder._finish_target("_gaia_unknown_target")

    downstream = _ReentrantFinder(target_name, patch_finder, recording_loader)
    saved_meta = list(sys.meta_path)
    sys.meta_path[:] = [patch_finder, downstream]
    try:
        search_path = ["/custom/path"]
        first = patch_finder.find_spec(target_name, search_path, sentinel_mod)
        assert first is not None
        assert isinstance(first.loader, _PatchLoader)
        assert downstream.calls == [(target_name, search_path, sentinel_mod)]
        assert downstream.reentrant_results == [None]

        # After find_spec returns, _in_flight is cleared so a second lookup still resolves.
        second = patch_finder.find_spec(target_name, search_path, sentinel_mod)
        assert second is not None
        assert len(downstream.calls) == 2

        # Unknown module names return None without calling downstream finders.
        assert patch_finder.find_spec("_gaia_untracked", search_path, sentinel_mod) is None
        assert len(downstream.calls) == 2
    finally:
        sys.meta_path[:] = saved_meta


@pytest.mark.unit
def test_every_patch_target_names_an_existing_patch_module() -> None:
    """Every entry in PATCH_TARGETS resolves to a real module under app/patches/."""
    patches_dir = Path(__file__).resolve().parents[3] / "app" / "patches"
    registered = {
        module_name.removeprefix("app.patches.")
        for specs in PATCH_TARGETS.values()
        for module_name, _ in specs
    }
    on_disk = {p.stem for p in patches_dir.glob("*.py") if p.stem not in {"__init__", "loader"}}
    assert registered == on_disk
