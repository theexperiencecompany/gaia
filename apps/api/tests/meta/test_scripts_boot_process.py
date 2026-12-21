"""Every runnable API script boots through boot_process, never by hand.

A script has no app lifespan. boot_process is the one bootstrap: it captures the running loop
(worker threads reach Postgres and Redis on it) and registers the lazy providers. A script that
registered providers by hand skipped the loop capture, and one that skipped both failed in prod
on its first Composio call while printing success.
"""

import ast
from pathlib import Path

import pytest

# Read from the checkout, not via app/: the mutation lane runs a relocated app/ with no repo around it.
API_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_TREES = (API_ROOT / "scripts", API_ROOT / "app" / "scripts")
HAND_BOOTSTRAP = {"register_lazy_providers", "capture_running_loop", "unified_startup"}
# Overriding a provider after boot_process is fine (the evals swap in a per-case graph).
REGISTRY_CALLS = {"register", "get", "aget"}
#: The scripts the image ships and the CLI or a deploy runs: their entries must boot the database.
SHIPPED_SCRIPTS = API_ROOT / "app" / "scripts"


def _called_name(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def _is_registry_call(call: ast.Call, attrs: set[str]) -> bool:
    func = call.func
    return (
        isinstance(func, ast.Attribute)
        and func.attr in attrs
        and isinstance(func.value, ast.Name)
        and func.value.id == "providers"
    )


def boot_violations(source: str) -> list[str]:
    """Return why a script's source bootstraps wrongly; empty when it boots through boot_process."""
    calls = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Call)]
    found = [
        f"line {call.lineno}: {_called_name(call)}() by hand"
        for call in calls
        if _called_name(call) in HAND_BOOTSTRAP
    ]
    boots = [call.lineno for call in calls if _called_name(call) == "boot_process"]
    first_boot = min(boots, default=None)
    return found + [
        f"line {call.lineno}: providers.{_called_name(call)}() "
        + ("without boot_process()" if first_boot is None else "before boot_process()")
        for call in calls
        if _is_registry_call(call, REGISTRY_CALLS)
        and (first_boot is None or call.lineno < first_boot)
    ]


def unbooted_entries(source: str) -> list[str]:
    """Return each asyncio.run entry that reaches no database boot: not run_with_postgres(...), no boot_process."""
    calls = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Call)]
    if any(_called_name(call) == "boot_process" for call in calls):
        return []
    return [
        f"line {call.lineno}: asyncio.run() without run_with_postgres() or boot_process()"
        for call in calls
        if isinstance(call.func, ast.Attribute)
        and call.func.attr == "run"
        and isinstance(call.func.value, ast.Name)
        and call.func.value.id == "asyncio"
        and not (
            call.args
            and isinstance(call.args[0], ast.Call)
            and _called_name(call.args[0]) == "run_with_postgres"
        )
    ]


def _scripts() -> list[Path]:
    return sorted(path for tree in SCRIPT_TREES for path in tree.rglob("*.py"))


@pytest.mark.regression
def test_no_script_bootstraps_by_hand_or_reads_providers_unbooted() -> None:
    offenders = {
        str(path.relative_to(API_ROOT)): problems
        for path in _scripts()
        if (problems := boot_violations(path.read_text()))
    }

    assert offenders == {}, (
        "call boot_process(<context>) from the script's running loop instead; it captures the "
        f"loop and registers every provider: {offenders}"
    )


@pytest.mark.regression
def test_every_shipped_script_entry_boots_the_database() -> None:
    offenders = {
        str(path.relative_to(API_ROOT)): problems
        for path in sorted(SHIPPED_SCRIPTS.rglob("*.py"))
        if (problems := unbooted_entries(path.read_text()))
    }

    assert offenders == {}, (
        "run the entry as asyncio.run(run_with_postgres(work)) (or call boot_process() first): the "
        "Postgres engine is a lazy provider a bare script never registers, so its first query "
        f"raises KeyError 'postgresql_engine': {offenders}"
    )


def test_the_script_trees_are_found() -> None:
    assert len(_scripts()) > 50


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "asyncio.run(main())",
            ["line 1: asyncio.run() without run_with_postgres() or boot_process()"],
        ),
        ("asyncio.run(run_with_postgres(main()))", []),
        ("async def main():\n    boot_process()\nasyncio.run(main())", []),
        ("loop.run(main())", []),
    ],
)
def test_the_entry_check_names_an_unbooted_entry(source: str, expected: list[str]) -> None:
    assert unbooted_entries(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("register_lazy_providers()", ["line 1: register_lazy_providers() by hand"]),
        (
            "providers.register(name='x', loader_func=f)",
            ["line 1: providers.register() without boot_process()"],
        ),
        ("boot_process()\nproviders.register(name='x', loader_func=f)", []),
        (
            "boot_process()\nregister_lazy_providers()",
            ["line 2: register_lazy_providers() by hand"],
        ),
        ("capture_running_loop()", ["line 1: capture_running_loop() by hand"]),
        (
            "async def main():\n    await providers.aget('catalog_store')",
            ["line 2: providers.aget() without boot_process()"],
        ),
        ("boot_process()\nproviders.get('x')", []),
        (
            "async def main():\n    await providers.aget('catalog_store')\n    boot_process()",
            ["line 2: providers.aget() before boot_process()"],
        ),
        ("other.register(x)\nsettings.get('x')", []),
    ],
)
def test_the_check_names_each_wrong_form(source: str, expected: list[str]) -> None:
    assert boot_violations(source) == expected
