"""deploy.sh verify-alert-rules: the running Grafana has loaded exactly the rules the repo declares.

``docker`` is a fake on PATH: ``ps`` names a grafana container and ``exec``
answers Grafana's provisioning API with the rules it has loaded. The comparison is real.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess

import pytest

SCRIPT = Path(__file__).parent.parent / "deploy.sh"

DOCKER_STUB = """\
#!/usr/bin/env bash
case "$*" in
  *" ps -q "*) echo cid1 ;;
  *" exec cid1 "*) cat "$STATE/loaded.json" ;;
  *) echo "unexpected docker call: $*" >&2; exit 1 ;;
esac
"""


def _rules_file(uids: list[str]) -> str:
    return "apiVersion: 1\ngroups:\n  - name: g\n    rules:\n" + "".join(
        f"      - uid: {uid}\n        datasourceUid: prometheus\n" for uid in uids
    )


def _verify(
    tmp_path: Path, declared: list[str], loaded: list[str]
) -> subprocess.CompletedProcess[str]:
    rules = tmp_path / "alert-rules.yaml"
    rules.write_text(_rules_file(declared))
    (tmp_path / "loaded.json").write_text(json.dumps([{"uid": uid} for uid in loaded]))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(DOCKER_STUB)
    docker.chmod(0o755)
    return subprocess.run(
        ["bash", str(SCRIPT), "verify-alert-rules"],
        env={
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "STATE": str(tmp_path),
            "ALERT_RULES_FILE": str(rules),
            "GRAFANA_VERIFY_TIMEOUT_SECS": "0",
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_equal_sets_pass(tmp_path: Path) -> None:
    result = _verify(tmp_path, ["a", "b"], ["b", "a"])
    assert result.returncode == 0, result.stderr
    assert "exactly the 2 rules" in result.stdout


def test_uid_missing_from_grafana_fails(tmp_path: Path) -> None:
    result = _verify(tmp_path, ["a", "b", "c"], ["a"])
    assert result.returncode == 1
    assert "missing b, missing c" in result.stderr
    assert "extra" not in result.stderr.split("rules than")[-1]


def test_extra_uid_in_grafana_fails(tmp_path: Path) -> None:
    result = _verify(tmp_path, ["a"], ["a", "stale"])
    assert result.returncode == 1
    assert "extra stale" in result.stderr


@pytest.mark.regression
def test_a_rule_removed_from_the_file_but_still_loaded_fails(tmp_path: Path) -> None:
    """Regression: arq-worker-down and chromadb-down kept firing after their entries left the file."""
    result = _verify(tmp_path, ["a"], ["a", "gaia-chromadb-down"])
    assert result.returncode == 1
    assert "extra gaia-chromadb-down" in result.stderr
    assert "deleteRules" in result.stderr
