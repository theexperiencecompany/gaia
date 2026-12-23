"""Which mutants the lane's patched mutmut makes."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

PATCHES = Path(__file__).resolve().parents[5] / "scripts" / "test"
GENERATE = """\
import json, sys
import mutmut_decorated_patch
from mutmut.mutation.file_mutation import create_mutations
module, mutations, *_ = create_mutations("m.py", sys.argv[1])
print(json.dumps([module.code_for_node(x.mutated_node) for x in mutations]))
"""


def _mutants(source: str, tmp_path: Path) -> list[str]:
    (tmp_path / "pyproject.toml").write_text('[tool.mutmut]\nsource_paths = ["m.py"]\n')
    run = subprocess.run(
        [sys.executable, "-c", GENERATE, source],
        cwd=tmp_path,
        env={"PYTHONPATH": str(PATCHES)},
        capture_output=True,
        text=True,
        check=True,
    )
    mutants: list[str] = json.loads(run.stdout)
    return mutants


def test_the_type_of_a_cast_is_never_mutated_and_its_value_is(tmp_path: Path) -> None:
    """Nothing can catch a changed type, so each such mutant ran every mapped test to the end."""
    source = """def f(x):\n    return cast("dict[str, list[1]]", g("a", x))\n"""

    assert sorted(_mutants(source, tmp_path)) == sorted(
        [
            'cast("dict[str, list[1]]", None)',
            'cast(g("a", x))',
            'cast("dict[str, list[1]]", )',
            "g(None, x)",
            'g("a", None)',
            "g(x)",
            'g("a", )',
            '"XXaXX"',
            '"A"',
        ]
    )


def test_a_sqlalchemy_cast_has_its_expression_mutated_and_a_typing_cast_beside_it_does_not(
    tmp_path: Path,
) -> None:
    source = """from sqlalchemy import cast, func
from typing import cast as typing_cast

def f(x):
    return typing_cast("Rows", cast(g("a"), T))
"""

    mutants = _mutants(source, tmp_path)

    assert "cast(None, T)" in mutants
    assert '"XXaXX"' in mutants
    assert not [mutant for mutant in mutants if "ROWS" in mutant.upper() and "Rows" not in mutant]
    assert 'typing_cast(None, cast(g("a"), T))' not in mutants
