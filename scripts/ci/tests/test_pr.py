"""pr.py: the declared PR label set is read strictly and synced to GitHub, deleting none."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

import pytest
import yaml

CI = Path(__file__).resolve().parent.parent
REPO_ROOT = CI.parent.parent
SCRIPT = CI / "pr.py"
LABELS = REPO_ROOT / ".github" / "labels.yml"


def test_the_strict_labels_reader_agrees_with_a_yaml_parser() -> None:
    sys.path.insert(0, str(CI))
    import pr

    declared = [vars(label) for label in pr.load_labels()]

    assert declared == yaml.safe_load(LABELS.read_text())


def test_the_labels_reader_refuses_a_shape_it_does_not_understand(tmp_path: Path) -> None:
    sys.path.insert(0, str(CI))
    import pr

    broken = tmp_path / "labels.yml"
    broken.write_text("- name: bare\n")

    with pytest.raises(pr.LabelsFileError):
        pr.load_labels(broken)


def test_sync_labels_creates_every_declared_label_and_deletes_none(tmp_path: Path) -> None:
    calls = tmp_path / "calls.txt"
    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text(f'#!/bin/sh\necho "$@" >> {calls}\n')
    gh.chmod(0o755)

    result = subprocess.run(
        [sys.executable, str(SCRIPT), "sync-labels", "--repo", "o/r"],
        env={"PATH": f"{gh.parent}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )

    lines = calls.read_text().splitlines()
    assert result.returncode == 0, result.stderr
    assert len(lines) == len(yaml.safe_load(LABELS.read_text()))
    assert all(line.startswith("label create ") and line.endswith("--force") for line in lines)
