"""pr.py: a PR's ready label must equal its ticked checklist, with one size and an area.

`check` is driven as a subprocess over a pull_request event file, the way the
workflow runs it. The declared labels and the PR template are the real ones, so
a rename in either breaks here instead of in a PR.
"""

from __future__ import annotations

from collections.abc import Mapping
import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

CI = Path(__file__).resolve().parent.parent
REPO_ROOT = CI.parent.parent
SCRIPT = CI / "pr.py"
LABELS = REPO_ROOT / ".github" / "labels.yml"
TEMPLATE = REPO_ROOT / ".github" / "pull_request_template.md"

ITEMS = ("Code complete", "Proven", "Review clear", "CI green", "PR body complete")


def _body(ticked: int) -> str:
    rows = [
        f"- [{'x' if index < ticked else ' '}] {item}: detail" for index, item in enumerate(ITEMS)
    ]
    return (
        "## Merge readiness\n\n"
        + "\n".join(rows)
        + "\n\n## Post-merge steps\n\n- [ ] run the script\n"
    )


def _check(tmp_path: Path, body: str | None, labels: list[str]) -> subprocess.CompletedProcess[str]:
    event = {
        "pull_request": {"number": 7, "body": body, "labels": [{"name": name} for name in labels]}
    }
    path = tmp_path / "event.json"
    path.write_text(json.dumps(event))
    return subprocess.run(
        [sys.executable, str(SCRIPT), "check"],
        env={"GITHUB_EVENT_PATH": str(path)},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("ticked", range(6))
def test_the_ready_label_equal_to_twenty_per_ticked_item_passes(
    tmp_path: Path, ticked: int
) -> None:
    result = _check(tmp_path, _body(ticked), [f"ready: {ticked * 20}%", "size: S", "api"])

    assert result.returncode == 0, result.stdout


def test_a_ready_label_that_disagrees_with_the_checklist_names_the_fix(tmp_path: Path) -> None:
    result = _check(tmp_path, _body(3), ["ready: 40%", "size: S", "web"])

    assert result.returncode == 1
    assert 'gh pr edit 7 --add-label "ready: 60%" --remove-label "ready: 40%"' in result.stdout


def test_a_missing_ready_label_is_named(tmp_path: Path) -> None:
    result = _check(tmp_path, _body(0), ["size: S", "web"])

    assert result.returncode == 1
    assert 'gh pr edit 7 --add-label "ready: 0%"' in result.stdout


def test_two_ready_labels_fail_even_when_one_is_right(tmp_path: Path) -> None:
    result = _check(tmp_path, _body(2), ["ready: 40%", "ready: 60%", "size: S", "ci"])

    assert result.returncode == 1
    assert '--remove-label "ready: 60%"' in result.stdout


def test_no_size_label_fails(tmp_path: Path) -> None:
    result = _check(tmp_path, _body(1), ["ready: 20%", "docs"])

    assert result.returncode == 1
    assert "size label" in result.stdout


def test_two_size_labels_fail(tmp_path: Path) -> None:
    result = _check(tmp_path, _body(1), ["ready: 20%", "size: S", "size: M", "docs"])

    assert result.returncode == 1
    assert '--remove-label "size: S" --remove-label "size: M"' in result.stdout


def test_no_area_label_fails(tmp_path: Path) -> None:
    result = _check(tmp_path, _body(1), ["ready: 20%", "size: S", "deploy-steps"])

    assert result.returncode == 1
    assert "area label" in result.stdout


def test_several_areas_pass(tmp_path: Path) -> None:
    result = _check(tmp_path, _body(5), ["ready: 100%", "size: XL", "api", "web", "user-facing"])

    assert result.returncode == 0, result.stdout


def test_a_body_without_the_checklist_fails_naming_the_template(tmp_path: Path) -> None:
    result = _check(tmp_path, "## Summary\n\nDid a thing.\n", ["ready: 0%", "size: S", "api"])

    assert result.returncode == 1
    assert "pull_request_template.md" in result.stdout


def test_an_empty_body_fails_instead_of_crashing(tmp_path: Path) -> None:
    result = _check(tmp_path, None, ["ready: 0%", "size: S", "api"])

    assert result.returncode == 1
    assert "Traceback" not in result.stderr


def test_a_repeated_checklist_item_fails(tmp_path: Path) -> None:
    result = _check(
        tmp_path, _body(1) + "- [x] CI green: again\n", ["ready: 20%", "size: S", "api"]
    )

    assert result.returncode == 1
    assert "CI green" in result.stdout


def test_an_unrelated_checkbox_does_not_count_toward_readiness(tmp_path: Path) -> None:
    body = _body(0).replace("- [ ] run the script", "- [x] run the script")

    assert _check(tmp_path, body, ["ready: 0%", "size: S", "api"]).returncode == 0


def test_the_pr_template_carries_the_five_items_unticked() -> None:
    template = TEMPLATE.read_text()

    for item in ITEMS:
        assert f"- [ ] {item}:" in template


def test_the_strict_labels_reader_agrees_with_a_yaml_parser() -> None:
    sys.path.insert(0, str(CI))
    import pr

    declared = [vars(label) for label in pr.load_labels()]

    assert declared == yaml.safe_load(LABELS.read_text())


def test_every_ready_label_matches_the_checklist_scale() -> None:
    sys.path.insert(0, str(CI))
    import pr

    names = pr.names_in("ready", pr.load_labels())

    assert names == [f"ready: {step * 20}%" for step in range(len(ITEMS) + 1)]


def test_the_labels_reader_refuses_a_shape_it_does_not_understand(tmp_path: Path) -> None:
    sys.path.insert(0, str(CI))
    import pr

    broken = tmp_path / "labels.yml"
    broken.write_text("- name: bare\n")

    with pytest.raises(pr.ReadinessError):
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
    assert "label create ready: 60% --repo o/r --color FBCA04" in lines[3]


def _local_check(
    tmp_path: Path, args: list[str], pull: Mapping[str, object] | None
) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    gh = bin_dir / "gh"
    payload = tmp_path / "pull.json"
    payload.write_text(json.dumps(pull))
    gh.write_text(f'#!/bin/sh\ncat "{payload}"\n')
    gh.chmod(0o755)
    return subprocess.run(
        [sys.executable, str(SCRIPT), "check", *args],
        env={"PATH": f"{bin_dir}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )


def test_pr_flag_reads_the_pull_through_gh_and_runs_the_same_check(tmp_path: Path) -> None:
    pull = {"body": _body(3), "labels": [{"name": n} for n in ("ready: 60%", "size: S", "api")]}

    assert _local_check(tmp_path, ["--pr", "7"], pull).returncode == 0

    pull["labels"] = [{"name": n} for n in ("ready: 20%", "size: S", "api")]
    result = _local_check(tmp_path, ["--pr", "7"], pull)
    assert result.returncode == 1
    assert 'gh pr edit 7 --add-label "ready: 60%"' in result.stdout


def test_no_event_and_no_pr_flag_fails_in_one_line_naming_both_options(tmp_path: Path) -> None:
    result = _local_check(tmp_path, [], None)

    assert result.returncode == 2
    assert "GITHUB_EVENT_PATH" in result.stderr
    assert "--pr" in result.stderr
    assert "Traceback" not in result.stderr
