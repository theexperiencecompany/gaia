"""Which model checks and property files a change re-runs; anything unknown must re-run all."""

import importlib.util
import json
from pathlib import Path
import sys

import pytest

REPO = Path(__file__).resolve().parents[3]
PROTOCOLS = REPO / "verification" / "python-protocols"
CONTRACTS = REPO / "verification" / "python-contracts"
sys.path += [str(PROTOCOLS), str(CONTRACTS), str(REPO / "verification")]

import changed_files
from closure import Parsed, UnknownImportError, import_closure
from harness.selection import areas_to_check, reads_more_than_itself

_spec = importlib.util.spec_from_file_location("contracts_check", CONTRACTS / "check.py")
assert _spec is not None and _spec.loader is not None
contracts_check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(contracts_check)


def _write(root: Path, files: dict[str, str]) -> None:
    for name, source in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(source)


@pytest.fixture
def areas(tmp_path: Path) -> Path:
    own = "from typing import Literal\nfrom harness.mutants import Mutant\n"
    _write(
        tmp_path,
        {f"{area}/{name}.py": own for area in ("claims", "locks") for name in ("model", "mutants")},
    )
    return tmp_path


def _selected(here: Path, *changed: str) -> set[str]:
    selected: set[str] = areas_to_check(changed, ["claims", "locks"], here)
    return selected


@pytest.mark.parametrize("name", ["model.py", "mutants.py"])
def test_a_model_or_mutant_change_rechecks_only_its_area(areas: Path, name: str) -> None:
    assert _selected(areas, f"verification/python-protocols/locks/{name}") == {"locks"}


def test_code_the_models_never_read_rechecks_no_area(areas: Path) -> None:
    assert not _selected(
        areas,
        "apps/api/app/utils/money.py",
        "libs/shared/py/ids.py",
        "verification/python-protocols/locks/conformance.py",
        "verification/python-protocols/locks/probe_keys.py",
        "verification/python-protocols/awaiting_founder/wipe/model.py",
    )


@pytest.mark.parametrize(
    "changed",
    [
        "verification/python-protocols/harness/tlc.py",
        "verification/python-protocols/check.py",
        "verification/python-protocols/locks/shared_states.py",
        "verification/python-protocols/gone/model.py",
        "verification/changed_files.py",
        "apps/api/pyproject.toml",
        "uv.lock",
        "mise.toml",
    ],
)
def test_anything_else_rechecks_every_area(areas: Path, changed: str) -> None:
    assert _selected(areas, changed) == {"claims", "locks"}


def test_a_model_importing_product_code_is_always_checked(areas: Path) -> None:
    _write(areas, {"claims/model.py": "from app.constants import auth\n"})

    assert _selected(areas, "apps/api/app/constants/auth.py") == {"claims"}


def test_every_real_model_is_self_contained() -> None:
    reaching_out = [
        area.parent.name
        for area in PROTOCOLS.glob("*/model.py")
        if reads_more_than_itself(area.parent)
    ]

    assert reaching_out == []


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _write(
        tmp_path,
        {
            "verification/python-contracts/money/money_props.py": "from app.utils import money\n",
            "verification/python-contracts/ids/id_props.py": "import shared.py.ids\n",
            "apps/api/app/__init__.py": "",
            "apps/api/app/utils/__init__.py": "",
            "apps/api/app/utils/money.py": "from .rounding import half_even\n",
            "apps/api/app/utils/rounding.py": "patch('app.config.rates.load')\n",
            "apps/api/app/config/rates.py": "",
            "apps/api/app/other.py": "",
            "libs/shared/py/ids.py": "",
        },
    )
    return tmp_path


MONEY = "verification/python-contracts/money/money_props.py"
IDS = "verification/python-contracts/ids/id_props.py"


def _checked(repo: Path, *changed: str) -> set[str]:
    selected: set[str] = contracts_check.files_to_check(changed, [IDS, MONEY], repo)
    return selected


def test_the_closure_follows_packages_relative_imports_and_patch_targets(repo: Path) -> None:
    assert import_closure(repo / MONEY, repo) == {
        MONEY,
        "apps/api/app/__init__.py",
        "apps/api/app/utils/__init__.py",
        "apps/api/app/utils/money.py",
        "apps/api/app/utils/rounding.py",
        "apps/api/app/config/rates.py",
    }


@pytest.mark.parametrize(
    "source",
    ["from app.gone import thing\n", "import importlib\nimportlib.import_module(name)\n"],
)
def test_an_import_that_cannot_be_followed_is_unknown(repo: Path, source: str) -> None:
    _write(repo, {"apps/api/app/config/rates.py": source})

    with pytest.raises(UnknownImportError):
        import_closure(repo / MONEY, repo)
    assert _checked(repo, "apps/api/app/other.py") == {MONEY}


def test_a_change_rechecks_only_the_files_that_import_it(repo: Path) -> None:
    assert _checked(repo, "apps/api/app/config/rates.py") == {MONEY}
    assert _checked(repo, "libs/shared/py/ids.py") == {IDS}
    assert _checked(repo, IDS) == {IDS}
    assert _checked(repo, "apps/api/app/other.py") == set()


@pytest.mark.parametrize(
    "changed",
    ["uv.lock", "verification/python-contracts/check.py", "verification/changed_files.py"],
)
def test_a_tooling_or_version_change_rechecks_every_file(repo: Path, changed: str) -> None:
    assert _checked(repo, changed) == {IDS, MONEY}


def test_nx_selects_the_check_for_every_file_a_property_imports() -> None:
    """A file outside the target's globs would change without the check ever running."""
    project = json.loads((CONTRACTS / "project.json").read_text())
    globs = [
        entry.removeprefix("{workspaceRoot}/").partition("**/*.py")[0].partition("*.py")[0]
        for entry in project["targets"]["check"]["inputs"]
        if isinstance(entry, str) and entry.startswith("{workspaceRoot}/") and "*.py" in entry
    ]
    parsed: Parsed = {}
    imported = {
        path
        for file in CONTRACTS.glob("*/*_props.py")
        for path in import_closure(file, REPO, parsed)
        if not path.startswith("verification/")
    }

    assert sorted(path for path in imported if not path.startswith(tuple(globs))) == []


@pytest.mark.parametrize(
    ("answer", "expected"),
    [("__FULL__", None), ("", None), ("a.py\nb/c.py", ["a.py", "b/c.py"])],
)
def test_a_full_scan_or_an_empty_answer_checks_everything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: str, expected: list[str] | None
) -> None:
    _write(tmp_path, {"scripts/ci/changes.sh": f"printf '%s\\n' '{answer}'\n"})
    monkeypatch.setattr(changed_files, "ROOT", tmp_path)

    assert changed_files.changed_for("project:check", "py") == expected
