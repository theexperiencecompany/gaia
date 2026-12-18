"""Check one model with tla-py and TLC: the pinned TLC jar, a Java runtime, the verdict."""

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request

TLC_VERSION = "v1.8.0"
TLC_SHA256 = "b6cd3c359d6b9f5ee8af6699fb8e0e87606cbbff644954fbe79fd8f4b68da6f7"
TLC_URL = f"https://github.com/tlaplus/tlaplus/releases/download/{TLC_VERSION}/tla2tools.jar"
MIN_JAVA = 11
#: tla-py's exit codes (tla_py/cli.py): a pass, and a broken invariant.
PASSED = 0
VIOLATED = 12
#: A model has this long; the largest finishes in seconds on an idle runner.
MODEL_TIMEOUT_SECONDS = 600


class SetupError(Exception):
    """TLC can't run here: no Java, or a jar that doesn't match its pinned checksum."""


@dataclass(frozen=True)
class Verdict:
    """tla-py's exit code on a model and what it printed."""

    code: int
    output: str

    def violated(self, invariant: str) -> bool:
        """Say whether TLC reported this invariant broken."""
        return self.code == VIOLATED and f"Invariant {invariant} is violated." in self.output


def tlc_jar() -> Path:
    """Return the pinned tla2tools.jar, downloading it once into the user cache."""
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "gaia-verification"
    jar = cache / f"tla2tools-{TLC_VERSION}.jar"
    if not jar.is_file():
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as partial:
            with urllib.request.urlopen(TLC_URL, timeout=120) as response:
                shutil.copyfileobj(response, partial)
        Path(partial.name).replace(jar)
    digest = hashlib.sha256(jar.read_bytes()).hexdigest()
    if digest != TLC_SHA256:
        jar.unlink()
        raise SetupError(
            f"{TLC_URL} has sha256 {digest}, not the pinned {TLC_SHA256}; refusing to run it"
        )
    return jar


def require_java() -> None:
    """Fail unless a Java runtime of at least MIN_JAVA is on PATH, as TLC needs."""
    java = shutil.which("java")
    if java is None:
        raise SetupError(
            f"TLC needs Java {MIN_JAVA}+ on PATH (locally: `mise use java@temurin-21`)"
        )
    shown = subprocess.run([java, "-version"], capture_output=True, text=True, check=False)
    match = re.search(r'version "(\d+)', shown.stderr)
    if shown.returncode != 0 or match is None:
        raise SetupError(f"`java -version` failed, so TLC can't start:\n{shown.stderr}")
    if int(match.group(1)) < MIN_JAVA:
        raise SetupError(f"TLC needs Java {MIN_JAVA}+; PATH has Java {match.group(1)}")


def check_model(model: Path, jar: Path) -> Verdict:
    """Run tla-py on a model: TLC on its TLA+ translation, cross-checked against the Python."""
    tla_py = Path(sys.executable).parent / "tla-py"
    run = subprocess.run(
        [str(tla_py), str(model)],
        capture_output=True,
        text=True,
        check=False,
        timeout=MODEL_TIMEOUT_SECONDS,
        env={**os.environ, "TLA2TOOLS_JAR": str(jar)},
    )
    return Verdict(run.returncode, run.stdout + run.stderr)
