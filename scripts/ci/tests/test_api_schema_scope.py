"""One scope decides when the generated API contract is re-checked.

`apps/api/openapi.json` and the TypeScript generated from it are build outputs,
so the local lane table and the CI job that fails on drift have to agree on what
can change them. They did not — both ignored `apps/api/pyproject.toml` and
`uv.lock`, so a FastAPI or Pydantic bump changed the generated document with
nothing checking it.

The source of truth is the ci:api-schema nx task's inputs: CI gates the check on it.
"""

from __future__ import annotations

from pathlib import Path

from lib import nx_affected
import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
TASK = "ci:api-schema"

# A bump to either one re-generates the document without touching a route.
DEPENDENCY_MANIFESTS = ("apps/api/pyproject.toml", "uv.lock")


def _reaches(path: str) -> bool:
    return TASK in nx_affected.select(["--files", path]).tasks


@pytest.mark.parametrize("manifest", DEPENDENCY_MANIFESTS)
def test_a_dependency_manifest_reruns_the_check(manifest: str) -> None:
    """A FastAPI/Pydantic bump changes the generated output with no route edit."""
    assert _reaches(manifest)


@pytest.mark.parametrize(
    "path",
    [
        "apps/api/app/api/v1/endpoints/todos.py",
        "libs/shared/py/analytics/catalog/__init__.py",
        "apps/api/scripts/export_openapi.py",
        "apps/api/scripts/openapi_contract.py",
        "apps/api/openapi.json",
        "libs/shared/ts/src/api/generated/schema.d.ts",
        "scripts/ci/checks.mjs",
    ],
)
def test_a_source_it_generates_from_reruns_the_check(path: str) -> None:
    """The route code, the shared models it imports, the exporter and the artifacts themselves."""
    assert _reaches(path)


@pytest.mark.parametrize("path", ["apps/web/src/app/page.tsx", "docs/release-notes.mdx"])
def test_what_cannot_change_the_document_does_not(path: str) -> None:
    """Scoping is only useful while it still says no."""
    assert not _reaches(path)
