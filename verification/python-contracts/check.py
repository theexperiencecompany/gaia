"""Check every CrossHair properties file, or those whose import closure the change touched.

Exits 1 when any file has a counterexample or cannot be checked, printing what CrossHair said.
"""

import argparse
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.append(str(HERE.parent))
from changed_files import changed_for
from closure import Parsed, UnknownImportError, import_closure

#: CrossHair processes at once, one per runner core.
MAX_PARALLEL_FILES = 4
CROSSHAIR = ("check", "--analysis_kind", "asserts", "--per_condition_timeout", "25")
#: Trees whose Python a properties file reaches only by importing it.
PRODUCT_ROOTS = ("apps", "libs")
#: The API is an application, not an installed package: its `app` is found by path.
API = ROOT / "apps" / "api"


def files_to_check(changed: Sequence[str], props: Sequence[str], repo: Path) -> set[str]:
    """Return the properties files the changed repo paths could move; unknown means all."""
    closures: dict[str, frozenset[str]] = {}
    selected: set[str] = set()
    parsed: Parsed = {}
    for file in props:
        try:
            closures[file] = import_closure(repo / file, repo, parsed)
        except UnknownImportError as unknown:
            print(f"{file} is always checked: {unknown}")
            selected.add(file)
    for path in changed:
        parts = PurePosixPath(path)
        is_product = parts.parts[0] in PRODUCT_ROOTS and parts.suffix == ".py"
        if path not in props and not is_product:
            return set(props)
        selected |= {file for file, closure in closures.items() if path in closure}
    return selected


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--changed-for",
        metavar="TASK",
        help="check only what the files changes.sh lists for this nx task can move",
    )
    options = parser.parse_args()
    props = sorted(path.relative_to(ROOT).as_posix() for path in HERE.glob("*/*_props.py"))
    if not props:
        print(f"no *_props.py under {HERE}")
        sys.exit(1)
    changed = changed_for(options.changed_for, "py") if options.changed_for else None
    checked = props
    if changed is None:
        print("Checking every properties file.")
    else:
        selected = files_to_check(changed, props, ROOT)
        checked = [file for file in props if file in selected]
        skipped = [PurePosixPath(file).stem for file in props if file not in selected]
        print(f"Checking {len(checked)} of {len(props)} properties files.")
        if skipped:
            print(f"Skipped, as nothing they import changed: {', '.join(skipped)}")
    crosshair = str(Path(sys.executable).parent / "crosshair")
    failed = False
    with ThreadPoolExecutor(MAX_PARALLEL_FILES) as pool:
        for file, (code, output, seconds) in zip(
            checked, pool.map(lambda file: _check(crosshair, file), checked), strict=True
        ):
            print(f"{'ok ' if code == 0 else 'BAD'} {file} ({seconds:.1f}s)")
            if output:
                print(output)
            failed = failed or code != 0
    if failed:
        sys.exit(1)


def _check(crosshair: str, file: str) -> tuple[int, str, float]:
    started = time.monotonic()
    run = subprocess.run(
        [crosshair, *CROSSHAIR, file],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(API)},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    return run.returncode, run.stdout.rstrip(), time.monotonic() - started


if __name__ == "__main__":
    main()
