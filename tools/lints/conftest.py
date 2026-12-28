"""Keep the lints' machine-wide fact cache out of the tests."""

from pathlib import Path

import _file_facts
import docstring_slop
import pytest


@pytest.fixture(autouse=True)
def lint_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    cache = tmp_path / "lint-cache"
    monkeypatch.setenv(_file_facts.CACHE_ENV, str(cache))
    # A file under no pyproject.toml is judged against this repo's app: 35 s of CPU for each test.
    monkeypatch.setattr(docstring_slop, "_DEFAULT_APP_ROOT", tmp_path / "no-app")
    return cache
