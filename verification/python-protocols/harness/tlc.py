"""Check one model with tla-py and TLC: a Java runtime and the verdict; tla-python fetches and verifies the pinned TLC jar."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

MIN_JAVA = 11
#: tla-py's exit codes (tla_py/cli.py): a pass, and a broken invariant.
PASSED = 0
VIOLATED = 12
#: A model has this long; the largest finishes in seconds on an idle runner.
MODEL_TIMEOUT_SECONDS = 600
#: These runs end before the optimising JIT pays for itself: C1 only halves the TLC CPU time.
JVM_OPTIONS = "-XX:TieredStopAtLevel=1"


class SetupError(Exception):
    """TLC can't run here: no Java of the version TLC needs."""


@dataclass(frozen=True)
class Verdict:
    """tla-py's exit code on a model and what it printed."""

    code: int
    output: str

    def violated(self, invariant: str) -> bool:
        """Say whether TLC reported this invariant broken."""
        return self.code == VIOLATED and f"Invariant {invariant} is violated." in self.output


def require_java() -> None:
    """Fail unless a Java runtime of at least MIN_JAVA is on PATH, as TLC needs."""
    java = shutil.which("java")
    if java is None:
        raise SetupError(
            f"TLC needs Java {MIN_JAVA}+ on PATH; mise.toml pins one: run `mise install`"
        )
    shown = subprocess.run([java, "-version"], capture_output=True, text=True, check=False)
    match = re.search(r'version "(\d+)', shown.stderr)
    if shown.returncode != 0 or match is None:
        raise SetupError(
            f"`java -version` failed, so TLC can't start (`mise install` provides mise.toml's JDK):\n"
            f"{shown.stderr}"
        )
    if int(match.group(1)) < MIN_JAVA:
        raise SetupError(f"TLC needs Java {MIN_JAVA}+; PATH has Java {match.group(1)}")


def check_model(model: Path, jar: Path) -> Verdict:
    """Run tla-py on a model: TLC on its TLA+ translation, cross-checked against the Python."""
    tla_py = Path(sys.executable).parent / "tla-py"
    run = subprocess.run(
        # Named, or tla-py runs only the Python when TLC cannot check the model.
        [str(tla_py), "--engine", "tlc", str(model)],
        capture_output=True,
        text=True,
        check=False,
        timeout=MODEL_TIMEOUT_SECONDS,
        env={**os.environ, "TLA2TOOLS_JAR": str(jar), "JAVA_TOOL_OPTIONS": JVM_OPTIONS},
    )
    return Verdict(run.returncode, run.stdout + run.stderr)
