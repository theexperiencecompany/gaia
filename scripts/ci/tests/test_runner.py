"""runner.py: the script paths the workflows name, and run-job's status target."""

from __future__ import annotations

import re

from github_fake import RUNNER
import pytest
import runner as runner_mod


def test_every_ci_script_path_in_the_workflows_resolves() -> None:
    """A rename once put the subcommand into the composite's SCRIPT path: exit 127, every lane skipped."""
    repo = RUNNER.parent.parent.parent
    pattern = re.compile(r"scripts/ci/[A-Za-z0-9_./-]+\.(?:sh|py)\b")
    missing = []
    for path in [*sorted(repo.glob(".github/**/*.yml")), repo / "mise.toml"]:
        for ref in pattern.findall(path.read_text()):
            if not (repo / ref).is_file():
                missing.append(f"{path.relative_to(repo)} -> {ref}")
    assert not missing, missing


def test_run_job_refuses_to_post_without_this_jobs_check_run_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("GITHUB_REPOSITORY", "HEAD_SHA", "GITHUB_RUN_ID"):
        monkeypatch.setenv(name, "x")
    monkeypatch.delenv("NO_POST", raising=False)
    monkeypatch.setenv("JOB_CHECK_RUN_ID", "")

    with pytest.raises(runner_mod.Die, match="JOB_CHECK_RUN_ID"):
        runner_mod._post_target()
