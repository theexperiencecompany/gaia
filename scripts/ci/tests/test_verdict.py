"""regression-proof-verdict: what counts as proof that a bug existed on base.

The verdict reads JUnit, and JUnit records a skip as neither a failure nor an
error — so "not failed and not errored" quietly swept skips in with the passes.
The lane then told the author their fix was not needed and their test did not
exercise the bug it names, about a test that never ran at all. Every contract
test skips without ``USE_REAL_SERVICES=1``, so that is not a corner case.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
import io
import json
import os
from pathlib import Path
import subprocess
from typing import Any, NamedTuple
import zipfile

from doc_shape import mapping
from github_fake import FakeGitHub, Reply, Request
from lib import nx_affected
import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
import verdict


def _junit(tmp_path: Path, name: str, inner: str) -> str:
    path = tmp_path / "junit.xml"
    path.write_text(
        f'<testsuites><testsuite name="pytest"><testcase classname="tests.contracts.test_x" '
        f'file="tests/contracts/test_x.py" line="41" name="{name}">{inner}</testcase>'
        "</testsuite></testsuites>"
    )
    return str(path)


def test_a_skipped_test_is_not_proof(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    junit = _junit(tmp_path, "test_bug", '<skipped message="needs real Postgres"/>')

    assert verdict.cmd_regression_proof_verdict([junit, "--out", str(tmp_path / "v")]) == 1

    out = capsys.readouterr().out
    assert "SKIPPED on base" in out
    assert "PASS on base" not in out


def test_a_failure_on_base_is_proof(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    junit = _junit(tmp_path, "test_bug", '<failure message="assert False"/>')

    assert verdict.cmd_regression_proof_verdict([junit, "--out", str(tmp_path / "v")]) == 0
    assert "fail on base as required" in capsys.readouterr().out


SCOPED_FILES = [
    "apps/api/tests/unit/services/test_a.py",
    "apps/api/tests/unit/workers/test_b.py",
    "apps/api/tests/meta/test_c.py",
    "apps/api/tests/e2e/test_d.py",
    "apps/api/tests/contracts/test_e.py",
    "apps/api/tests/integration/real/browser/test_f.py",
    "apps/api/tests/test_top_level.py",
]


def _scope(services: str, capsys: pytest.CaptureFixture[str]) -> list[str]:
    assert verdict.cmd_regression_proof_scope(["--services", services, *SCOPED_FILES]) == 0
    return capsys.readouterr().out.split()


def test_the_service_free_scope_keeps_the_files_the_unit_slices_own(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _scope("false", capsys) == SCOPED_FILES[:3]


def test_the_services_scope_keeps_every_other_file_so_none_goes_unproven(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A file no service-free slice owns, a top-level one included, stays with the queue's run."""
    assert _scope("true", capsys) == SCOPED_FILES[3:]


def test_the_scope_refuses_a_services_value_it_does_not_know() -> None:
    with pytest.raises(SystemExit) as stopped:
        verdict.cmd_regression_proof_scope(["--services", "unit", *SCOPED_FILES])
    assert stopped.value.code == 2


def test_a_pass_on_base_still_fails_the_lane(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    junit = _junit(tmp_path, "test_bug", "")

    assert verdict.cmd_regression_proof_verdict([junit, "--out", str(tmp_path / "v")]) == 1
    assert "PASS on base" in capsys.readouterr().out


def test_a_rejected_test_is_named_in_its_finding(tmp_path: Path) -> None:
    """A test that passed has no traceback, and pytest's report gives no file: its name is all there is."""
    junit = tmp_path / "junit.xml"
    junit.write_text(
        '<testsuites><testsuite name="pytest">'
        '<testcase classname="tests.unit.test_x" name="test_bug[GET-/a]"/>'
        "</testsuite></testsuites>"
    )

    args = [str(junit), "--path-prefix", "apps/api/", "--out", str(tmp_path / "v")]
    assert verdict.cmd_regression_proof_verdict(args) == 1

    (written,) = (tmp_path / "v").glob("*.json")
    (finding,) = json.loads(written.read_text())["findings"]
    assert "tests.unit.test_x::test_bug[GET-/a]" in finding["message"]
    assert finding["file"] == ""


# ---------------------------------------------------------------------------
# The verdict contract: emit writes all three at once, consolidate reads them.
# ---------------------------------------------------------------------------


def _emit(tmp_path: Path, *args: str) -> int:
    return verdict.cmd_emit(["--out", str(tmp_path / "v"), *args])


def _read(tmp_path: Path, lane: str) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((tmp_path / "v" / f"{lane}.json").read_text())
    return loaded


def test_a_finding_message_may_contain_colons(tmp_path: Path) -> None:
    # Splitting on every colon would truncate exactly the messages worth
    # reading — tool codes and assertions are full of them.
    _emit(
        tmp_path,
        "--lane",
        "types-api",
        "--status",
        "fail",
        "--summary",
        "1 error",
        "--finding",
        "app/x.py:9:error: Incompatible return value type (got: int)",
    )
    (found,) = _read(tmp_path, "types-api")["findings"]
    assert found["message"] == "error: Incompatible return value type (got: int)"


def test_a_detail_file_attaches_to_the_finding_it_follows(tmp_path: Path) -> None:
    first, second = tmp_path / "a.txt", tmp_path / "b.txt"
    first.write_text("assert 1 == 2")
    second.write_text("KeyError: 'x'")

    _emit(
        tmp_path,
        "--lane",
        "test-python/unit-a",
        "--status",
        "fail",
        "--summary",
        "2 failed",
        "--finding",
        "t/a.py:1:FAILED test_a",
        "--detail-file",
        str(first),
        "--finding",
        "t/b.py:2:ERROR test_b",
        "--detail-file",
        str(second),
    )

    findings = _read(tmp_path, "test-python/unit-a")["findings"]
    assert [f["detail"] for f in findings] == ["assert 1 == 2", "KeyError: 'x'"]


def test_a_skip_annotates_as_a_warning_not_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A skipped lane is not a red PR. Annotating it `::error` is how a lane
    # that legitimately had nothing to do reads as a failure.
    _emit(
        tmp_path,
        "--lane",
        "types-api",
        "--status",
        "skip",
        "--summary",
        "no Python changed",
        "--finding",
        "a.py:1:nothing to do",
    )
    captured = capsys.readouterr()
    assert "::warning file=a.py,line=1::nothing to do" in captured.out
    assert "::error" not in captured.out


def test_emit_reports_but_does_not_decide(tmp_path: Path) -> None:
    # It exits 0 on a failure on purpose: it is called from `if: always()`
    # steps, and the dying belongs at the call site (`ci_verdict_die`).
    assert _emit(tmp_path, "--lane", "x", "--status", "fail", "--summary", "no") == 0


def test_only_if_missing_never_overwrites_a_real_verdict(tmp_path: Path) -> None:
    # The timeout step in the upload-verdict composite runs after the lane; a
    # lane that DID report must keep its own findings.
    _emit(tmp_path, "--lane", "x", "--status", "fail", "--summary", "the real one")
    _emit(
        tmp_path,
        "--lane",
        "x",
        "--status",
        "timed_out",
        "--summary",
        "guessed",
        "--only-if-missing",
    )
    assert _read(tmp_path, "x")["summary"] == "the real one"


def _consolidate(tmp_path: Path, expect: str) -> int:
    return verdict.cmd_consolidate([str(tmp_path / "v"), "--expect", expect])


def test_consolidate_fails_a_lane_that_never_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The enforcement. A lane that stops running looks exactly like a lane with
    # no failures, and this is the only thing that can tell them apart.
    _emit(tmp_path, "--lane", "biome", "--status", "pass", "--summary", "ok")

    assert _consolidate(tmp_path, "biome=success,dead-code=success") == 1
    assert "NO VERDICT" in capsys.readouterr().out


def test_consolidate_lets_a_skipped_lane_report_nothing(tmp_path: Path) -> None:
    # A lane the `changes` job proved untouched runs no steps at all, so it
    # CANNOT write a verdict. Demanding one would red every TS-only PR.
    _emit(tmp_path, "--lane", "biome", "--status", "pass", "--summary", "ok")

    assert _consolidate(tmp_path, "biome=success,types-api=skipped") == 0


def test_a_timed_out_lane_is_not_reported_as_a_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The bug this replaces: the gate printed "failure" for a lane that merely
    # ran out of clock, sending readers to hunt a finding nobody had written.
    _emit(tmp_path, "--lane", "test-mutation", "--status", "timed_out", "--summary", "ran out")

    assert _consolidate(tmp_path, "test-mutation=success") == 1
    out = capsys.readouterr().out
    assert "TIMED_OUT" in out
    assert "FAIL" not in out


def test_a_cancelled_lane_with_no_verdict_reads_as_timed_out(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "v").mkdir()
    assert _consolidate(tmp_path, "semgrep=cancelled") == 1
    assert "timed_out" in capsys.readouterr().out


def test_consolidate_reports_the_worst_status_it_saw(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _emit(tmp_path, "--lane", "a", "--status", "pass", "--summary", "ok")
    _emit(tmp_path, "--lane", "b", "--status", "timed_out", "--summary", "clock")
    _emit(tmp_path, "--lane", "c", "--status", "fail", "--summary", "broken")

    assert _consolidate(tmp_path, "a=success,b=failure,c=failure") == 1
    # fail outranks timed_out: a real finding is what the reader should open
    # first, and a headline of TIMED_OUT would send them to the wrong place.
    assert "quality-gate: FAIL" in capsys.readouterr().out


def test_a_family_of_sub_unit_verdicts_satisfies_one_expected_lane(tmp_path: Path) -> None:
    # How many mutation shards or test-python slices exist is decided at
    # runtime, so the gate expects the family and each sub-unit reports itself.
    _emit(tmp_path, "--lane", "test-mutation/shard-0", "--status", "pass", "--summary", "ok")
    _emit(tmp_path, "--lane", "test-mutation/shard-1", "--status", "pass", "--summary", "ok")

    assert _consolidate(tmp_path, "test-mutation=success") == 0


def test_one_red_sub_unit_reds_the_family(tmp_path: Path) -> None:
    _emit(tmp_path, "--lane", "test-mutation/shard-0", "--status", "pass", "--summary", "ok")
    _emit(tmp_path, "--lane", "test-mutation/shard-1", "--status", "fail", "--summary", "survivor")

    assert _consolidate(tmp_path, "test-mutation=success") == 1


def test_a_verdict_nobody_expected_is_still_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Otherwise a lane could go quiet just by renaming itself, and the mutation
    # gate's per-module verdicts would be dropped from the table.
    _emit(
        tmp_path, "--lane", "mutation/app-services-x", "--status", "fail", "--summary", "survivor"
    )

    assert _consolidate(tmp_path, "biome=skipped") == 1
    assert "mutation/app-services-x" in capsys.readouterr().out


def test_pytest_verdict_points_at_the_failing_test(tmp_path: Path) -> None:
    junit = _junit(
        tmp_path, "test_bug", '<failure message="assert 1 == 2">E  assert 1 == 2</failure>'
    )

    verdict.cmd_pytest_verdict(
        [
            junit,
            "--lane",
            "test-python/unit-a",
            "--path-prefix",
            "apps/api/",
            "--exit-code",
            "1",
            "--out",
            str(tmp_path / "v"),
        ]
    )

    doc = _read(tmp_path, "test-python/unit-a")
    assert doc["status"] == "fail"
    (found,) = doc["findings"]
    assert found["file"] == "apps/api/tests/contracts/test_x.py"
    # JUnit's `line` is 0-based, GitHub annotations are 1-based.
    assert found["line"] == 42
    assert "FAILED" in found["message"]


def test_a_failure_the_flake_gate_accepted_does_not_red_the_lane(tmp_path: Path) -> None:
    # In the merge queue the flake gate exits 0 when the rerun passes, but the
    # JUnit is the first run's: reading it alone ejected PR #1579 twice.
    junit = _junit(tmp_path, "test_flaky", '<failure message="Timeout">E  Timeout</failure>')

    verdict.cmd_pytest_verdict(
        [junit, "--lane", "slice", "--exit-code", "0", "--out", str(tmp_path / "v")]
    )

    doc = _read(tmp_path, "slice")
    assert doc["status"] == "pass"
    (found,) = doc["findings"]
    assert found["message"].startswith("FLAKY")


def test_a_green_pytest_run_that_exited_nonzero_is_not_a_pass(tmp_path: Path) -> None:
    # The flake gate and the coverage threshold both fail the step with every
    # test green; a verdict of `pass` over a red step is worse than none.
    junit = _junit(tmp_path, "test_ok", "")

    verdict.cmd_pytest_verdict(
        [junit, "--lane", "slice", "--exit-code", "1", "--out", str(tmp_path / "v")]
    )

    assert _read(tmp_path, "slice")["status"] == "fail"


def test_a_real_xunit2_report_still_lands_on_the_failing_line(tmp_path: Path) -> None:
    # Verified against a real `pytest --junitxml` run, not invented: pytest's
    # DEFAULT family (xunit2) writes no file/line attributes at all. Reading
    # only the attributes annotated every failure at `<prefix>/` line 1, which
    # renders nowhere — and no hand-written fixture would have shown it.
    junit = tmp_path / "real.xml"
    junit.write_text(
        '<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests">'
        '<testsuite name="pytest" errors="0" failures="1" skipped="0" tests="2">'
        '<testcase classname="tests.unit.test_real" name="test_breaks" time="0.08">'
        '<failure message="assert 0 == 2">def test_breaks():\n'
        "        items = []\n"
        "&gt;       assert len(items) == 2\n"
        "E       assert 0 == 2\n\n"
        "tests/unit/test_real.py:7: AssertionError</failure></testcase>"
        '<testcase classname="tests.unit.test_real" name="test_passes" time="0.001" />'
        "</testsuite></testsuites>"
    )

    verdict.cmd_pytest_verdict(
        [
            str(junit),
            "--lane",
            "slice",
            "--path-prefix",
            "apps/api/",
            "--exit-code",
            "1",
            "--out",
            str(tmp_path / "v"),
        ]
    )

    (found,) = _read(tmp_path, "slice")["findings"]
    assert (found["file"], found["line"]) == ("apps/api/tests/unit/test_real.py", 7)


def test_only_if_missing_matches_by_lane_id_not_by_file_name(tmp_path: Path) -> None:
    # The mutation gate writes lane `mutation/shard-2` to `mutation/_shard-2.json`,
    # while `verdict_path` would look for `mutation/shard-2.json`. Checking the
    # path alone let the composite's status-derived fallback claim a lane id
    # that already had a real, finding-carrying verdict.
    theirs = tmp_path / "v" / "mutation" / "_shard-2.json"
    theirs.parent.mkdir(parents=True)
    theirs.write_text(
        json.dumps(
            {
                "lane": "mutation/shard-2",
                "status": "fail",
                "summary": "1 survivor",
                "findings": [],
                "advice": [],
            }
        )
    )

    _emit(
        tmp_path,
        "--lane",
        "mutation/shard-2",
        "--status",
        "pass",
        "--summary",
        "passed",
        "--only-if-missing",
    )

    assert not (tmp_path / "v" / "mutation" / "shard-2.json").exists()
    assert _consolidate(tmp_path, "test-mutation@mutation=success") == 1


def test_an_expect_entry_may_name_a_family_other_than_the_job(tmp_path: Path) -> None:
    # The gate's needs entry is `test-mutation`; the lanes it produces are
    # `mutation/<module>`, one per mutated module, and how many there are is
    # only known at runtime.
    _emit(tmp_path, "--lane", "mutation/app-services-budget", "--status", "pass", "--summary", "ok")
    _emit(tmp_path, "--lane", "mutation/app-agents-tools", "--status", "pass", "--summary", "ok")

    assert _consolidate(tmp_path, "test-mutation@mutation=success") == 0


def test_a_family_with_no_members_at_all_is_still_NO_VERDICT(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The enforcement has to survive the aliasing: a mutation job that ran and
    # produced nothing is the case this contract exists for.
    (tmp_path / "v").mkdir()

    assert _consolidate(tmp_path, "test-mutation@mutation=success") == 1
    out = capsys.readouterr().out
    assert "NO VERDICT" in out
    # Reported under the JOB name, which is what the reader sees in the checks
    # list — not under the family, which names no job.
    assert "test-mutation" in out


def test_a_family_that_reported_pass_still_fails_on_its_jobs_result(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A shard finished its modules and wrote PASS, then the job went red in a
    # LATER step — releasing the test services, stopping the sidecar, the upload
    # itself. `--only-if-missing` stands down on a lane that already reported,
    # so nothing in the verdict tree records that failure and the job result is
    # the only witness left. Trusting the verdicts alone made the required gate
    # green over a job GitHub calls failed.
    _emit(tmp_path, "--lane", "mutation/shard-0", "--status", "pass", "--summary", "clean")

    assert _consolidate(tmp_path, "test-mutation@mutation=failure") == 1
    assert "test-mutation" in capsys.readouterr().out


def test_every_planned_matrix_member_must_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # `mutation.py plan` packs the diff into a known number of shards, and one
    # verdict per shard is the only evidence each of them ran. A shard cancelled
    # before its `if: always()` upload leaves the family satisfied by its
    # siblings: the modules it was carrying go unmutated and nothing says so.
    # The count is of MEMBERS — direct children of the family — not of every
    # verdict under it, because one member reports many sub-unit lanes.
    _emit(tmp_path, "--lane", "mutation/shard-0", "--status", "pass", "--summary", "clean")
    _emit(tmp_path, "--lane", "mutation/app/services/x.py", "--status", "pass", "--summary", "ok")

    assert _consolidate(tmp_path, "test-mutation@mutation*2=success") == 1
    assert "1 of 2" in capsys.readouterr().out
    assert _consolidate(tmp_path, "test-mutation@mutation*1=success") == 0


def test_a_result_only_lane_passes_without_any_verdict(tmp_path: Path) -> None:
    # `select-runner` checks out the default branch and `probe` never checks
    # out, so neither can run the local upload composite. Demanding a verdict
    # from them reds every run; dropping them from the list un-enforces them.
    (tmp_path / "v").mkdir()

    assert _consolidate(tmp_path, "select-runner@result-only=success") == 0


def test_a_result_only_lane_still_reds_the_gate_when_its_job_failed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "v").mkdir()

    assert _consolidate(tmp_path, "select-runner@result-only=failure") == 1
    assert "fail" in capsys.readouterr().out


def test_a_result_only_lane_that_was_cancelled_reads_as_timed_out(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "v").mkdir()

    assert _consolidate(tmp_path, "probe@result-only=cancelled") == 1
    assert "timed_out" in capsys.readouterr().out


def test_result_only_is_opt_in_never_the_default_for_silence(tmp_path: Path) -> None:
    # The control for the three above: an ordinary lane that reports nothing is
    # still a failure. If `result-only` ever leaked into the default path, this
    # is what would notice.
    (tmp_path / "v").mkdir()

    assert _consolidate(tmp_path, "biome=success") == 1


# ---------------------------------------------------------------------------
# --job-status: the caller's job.status decides a silent lane's verdict.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("job_status", "expected"),
    [("success", "pass"), ("failure", "fail"), ("cancelled", "timed_out"), ("skipped", "skip")],
)
def test_the_job_status_decides_a_silent_lanes_verdict(
    tmp_path: Path, job_status: str, expected: str
) -> None:
    # This mapping used to be three `if: success()/failure()/cancelled()` steps
    # inside the composite. Inside a composite those functions evaluate the
    # ACTION's own prior steps, not the job, so the success branch always won:
    # run 34584038269's mutation shard 5/6 died in `setup-python-test-env` and
    # still uploaded {"lane": "mutation/shard-4", "status": "pass"}. The caller
    # now passes ${{ job.status }} and the mapping lives here, where this test
    # can reach it.
    _emit(tmp_path, "--lane", "lane", "--job-status", job_status)

    assert _read(tmp_path, "lane")["status"] == expected


def test_a_job_status_never_overwrites_the_lanes_own_verdict(tmp_path: Path) -> None:
    # The composite always runs; a lane that reported real findings keeps them
    # even when the job as a whole is green.
    _emit(
        tmp_path,
        "--lane",
        "lane",
        "--status",
        "fail",
        "--summary",
        "2 survivors",
        "--finding",
        "app/x.py:3:survivor",
    )

    _emit(tmp_path, "--lane", "lane", "--job-status", "success", "--only-if-missing")

    doc = _read(tmp_path, "lane")
    assert doc["status"] == "fail"
    assert doc["findings"]


def test_emit_refuses_both_a_status_and_a_job_status(tmp_path: Path) -> None:
    # They answer the same question two ways; silently preferring one is how a
    # caller ends up asserting something it did not mean.
    with pytest.raises(SystemExit):
        _emit(
            tmp_path, "--lane", "l", "--status", "pass", "--summary", "s", "--job-status", "failure"
        )
    with pytest.raises(SystemExit):
        _emit(tmp_path, "--lane", "l", "--summary", "s")


# ---------------------------------------------------------------------------
# Where verdicts live, and who owns them.
# ---------------------------------------------------------------------------


def test_a_verdict_this_job_does_not_own_is_rejected_by_name(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The real one: run 34586506166's gate table carried
    # `mutation/app/does_not_exist.py`, a fixture path written by an end-to-end
    # TEST that `test-harness-tools` ran, uploaded as that lane's verdict.
    _emit(tmp_path, "--lane", "test-harness-tools", "--job-status", "success")
    _emit(
        tmp_path, "--lane", "mutation/app/does_not_exist.py", "--status", "error", "--summary", "x"
    )

    code = verdict.cmd_check_ownership(
        ["--family", "test-harness-tools", "--out", str(tmp_path / "v")]
    )

    assert code == 1
    out = capsys.readouterr().out
    assert "does_not_exist.py" in out
    assert "::error file=" in out, "a stray file must point at itself, not at a phantom lane"


def test_a_family_owns_every_lane_beneath_it(tmp_path: Path) -> None:
    # The mutation shards pass `family: mutation` because mutation.py writes one
    # verdict per module there rather than under the shard's own lane.
    _emit(tmp_path, "--lane", "mutation/shard-4", "--job-status", "success")
    _emit(tmp_path, "--lane", "mutation/app-services-budget", "--status", "fail", "--summary", "x")

    assert verdict.cmd_check_ownership(["--family", "mutation", "--out", str(tmp_path / "v")]) == 0


def test_ownership_is_not_a_substring_match(tmp_path: Path) -> None:
    # `mutation-fixtures` is not under `mutation`; a prefix test without the
    # separator would quietly adopt it.
    _emit(tmp_path, "--lane", "mutation-fixtures", "--status", "error", "--summary", "x")

    assert verdict.cmd_check_ownership(["--family", "mutation", "--out", str(tmp_path / "v")]) == 1


@pytest.mark.parametrize(
    ("environment", "expected"),
    [
        ({"GAIA_VERDICT_DIR": "/explicit/dir", "RUNNER_TEMP": "/runner/tmp"}, "/explicit/dir"),
        ({"RUNNER_TEMP": "/runner/tmp"}, "/runner/tmp/verdicts"),
        ({}, None),
    ],
    ids=["env-var-wins", "runner-temp", "checkout-fallback"],
)
def test_dir_prints_the_directory_emit_would_write_to(
    environment: dict[str, str],
    expected: str | None,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # `mutation.py` reads this instead of re-deriving it. The bash version had
    # no RUNNER_TEMP rung, so on a runner it named the CHECKOUT while the
    # composite uploaded from the runner's temp dir — every verdict written
    # through it would have missed the gate silently.
    for key in (verdict.VERDICT_DIR_ENV, "RUNNER_TEMP"):
        monkeypatch.delenv(key, raising=False)
    for key, value in environment.items():
        monkeypatch.setenv(key, value)

    assert verdict.cmd_dir([]) == 0

    printed = capsys.readouterr().out
    assert printed == f"{expected or verdict.CHECKOUT_VERDICT_DIR}\n", (
        "one line, no trailing noise — a script reads this into a variable"
    )


def test_ci_verdict_still_finds_verdict_py_after_the_caller_changes_directory(
    tmp_path: Path,
) -> None:
    """`ci_verdict` is called from inside worktrees and scratch dirs.

    regression-proof sources log.sh as `../../scripts/ci/pytest.sh` does —
    through a relative path — and then `cd`s into the base worktree before it
    emits. Building the verdict.py path from ${BASH_SOURCE[0]} at CALL time
    resolved it against that new directory, and the lane died with "can't open
    …/../../scripts/ci/lib/../verdict.py" on run 34586500580 (#1202). The path
    has to be fixed at source time.
    """
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    script = (
        # Source through a RELATIVE path from apps/api, exactly like the lane.
        'cd "$REPO/apps/api" && source ../../scripts/ci/lib/log.sh && '
        f'cd "{elsewhere}" && '
        f'ci_verdict --lane probe --status pass --summary ok --out "{tmp_path}/verdicts"'
    )
    result = subprocess.run(
        ["bash", "-c", script],
        env={**os.environ, "REPO": str(REPO_ROOT)},
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "verdicts" / "probe.json").exists()


REPO = "theexperiencecompany/gaia"
CURRENT_RUN = 999


def _run_of(req: Request) -> int:
    return int(req.path.split("/runs/")[1].split("/")[0])


# --- reuse-plan --------------------------------------------------------------
#
# A push re-ran every lane its PR touched against the base, even when the push
# changed nothing a lane reads. reuse-plan carries a lane's last PASS forward
# when nothing in its scope and nothing in CI tooling changed since, on the
# head OR on the base the run merged it into — and never carries forward a
# failure, a pass on another base, or a pass it cannot diff against.


def _reuse_check(task: str, check: str | None, area: str | None, **extra: Any) -> nx_affected.Check:
    return nx_affected.Check(
        task=task, job="lint", check=check, area=area, events=None, branch=None,
        reuse=extra.pop("reuse", True), runner=extra.pop("runner", "nx"),
    )  # fmt: skip


REUSE_CHECKS = {
    c.task: c
    for c in [
        _reuse_check("ci:biome", "biome", "node"),
        _reuse_check("ci:ruff", "ruff", "python"),
        # Only gates its job; it posts no status, so there is no pass to reuse.
        _reuse_check("api:test", None, None),
        _reuse_check("ci:knip", "knip", "node", reuse=False),
        _reuse_check("ci:semgrep", "semgrep", "security", runner="action"),
    ]
}
AREAS = {c.check: c.area for c in REUSE_CHECKS.values() if c.check and c.area}


def _nx_stand_in(changed: list[str]) -> dict[str, list[dict[str, str]]]:
    """Answer as nx would for these lanes; the real file-to-task mapping is pinned in test_workflow_nx_gates."""
    reached: dict[str, list[dict[str, str]]] = {}
    for path in changed:
        tasks = (
            ["ci:biome", "ci:ruff"]
            if path.startswith(".github/")
            else ["ci:biome"]
            if path.endswith(".ts")
            else ["ci:ruff"]
            if path.endswith(".py")
            else []
        )
        for task in tasks:
            reached.setdefault(task, []).append({"kind": "input-file", "file": path})
    return reached


PASSED = {"biome": "passed", "ruff": "passed"}
PR_REPO = {"full_name": REPO}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _commit(repo: Path, path: str, body: str) -> str:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", path)
    return _git(repo, "rev-parse", "HEAD")


def _check_out_merge(repo: Path, base: str, head: str) -> None:
    """Leave HEAD where a pull_request checkout does: the merge of head into the base tip."""
    _git(repo, "checkout", "-q", "--detach", base)
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge", head)


class _Pr(NamedTuple):
    repo: Path
    base: str
    head: str


@pytest.fixture
def reuse_pr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Pr:
    """Build a master branch and a PR branch, one commit each — the state an anchor run validated."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "master")
    base = _commit(repo, "apps/web/a.ts", "one")
    _git(repo, "checkout", "-q", "-b", "pr")
    head = _commit(repo, "apps/api/x.py", "one")
    monkeypatch.setattr(verdict, "REPO_ROOT", repo)
    monkeypatch.setattr(verdict, "_affected_tasks", _nx_stand_in)
    monkeypatch.setattr(nx_affected, "checks", lambda: REUSE_CHECKS)
    return _Pr(repo, base, head)


def _push(pr: _Pr, path: str, body: str, *, base_change: tuple[str, str] | None = None) -> str:
    """Add a PR commit (and optionally a base commit), then check out their merge."""
    _git(pr.repo, "checkout", "-q", "pr")
    head = _commit(pr.repo, path, body)
    if base_change:
        _git(pr.repo, "checkout", "-q", "master")
        _commit(pr.repo, *base_change)
    _check_out_merge(pr.repo, "master", head)
    return head


def _record(job: str, checks: dict[str, str]) -> bytes:
    """Zip a job's check record the way upload-artifact serves it."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(verdict.CHECKS_RECORD, json.dumps({"job": job, "checks": checks}))
    return buffer.getvalue()


def _stub_runs(
    api: FakeGitHub,
    runs: list[tuple[int, str, str, str | None, dict[str, str]]],
    head_repository: dict[str, str] | None = PR_REPO,
) -> None:
    """Serve the PR's runs, newest first: (id, head sha, base ref, recorded base tip, {check: outcome}).

    Each run's checks come back as the `ci-checks-<job>` record its grouped job
    uploaded; a check missing from the dict is in no record at all.
    """
    listing = {
        "workflow_runs": [
            {
                "id": run_id,
                "status": "completed",
                "head_sha": sha,
                "head_repository": head_repository,
                "pull_requests": [{"base": {"ref": base}}],
            }
            for run_id, sha, base, _, _ in runs
        ]
    }
    artifacts = {
        run_id: [
            {
                "id": run_id * 10 + 1,
                "name": f"{verdict.CHECKS_ARTIFACT_PREFIX}lint",
                "expired": False,
            }
        ]
        for run_id, _, _, _, _ in runs
    }
    zips = {
        str(run_id * 10 + 1): _record(
            "lint", {check: outcome.split()[0] for check, outcome in results.items()}
        )
        for run_id, _, _, _, results in runs
    }
    jobs = {
        run_id: [
            {
                "name": "detect",
                "conclusion": "success",
                "check_run_url": f"https://api.github.com/repos/{REPO}/check-runs/{run_id}0",
            },
        ]
        for run_id, _, _, _, _ in runs
    }
    notes = {
        f"{run_id}0": [{"title": verdict.VALIDATED_BASE_TITLE, "message": recorded}]
        for run_id, _, _, recorded, _ in runs
        if recorded
    }

    def segment(req: Request, after: str) -> str:
        return req.path.split(after)[1].split("/")[0]

    api.on("GET", r"/actions/workflows/ci\.yml/runs$", Reply(body=listing))
    api.on(
        "GET",
        r"/actions/runs/\d+/artifacts$",
        responder=lambda req: Reply(body={"artifacts": artifacts[_run_of(req)]}),
    )
    api.on(
        "GET",
        r"/actions/artifacts/\d+/zip$",
        responder=lambda req: Reply(body=zips[segment(req, "/artifacts/")]),
    )
    api.on(
        "GET",
        r"/actions/runs/\d+/jobs$",
        responder=lambda req: Reply(body={"jobs": jobs[_run_of(req)]}),
    )
    api.on(
        "GET",
        r"/check-runs/\d+/annotations$",
        responder=lambda req: Reply(body=notes.get(segment(req, "/check-runs/"), [])),
    )


def _plan(
    pr: _Pr,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    head: str,
    *extra: str,
    capsys: pytest.CaptureFixture[str] | None = None,
) -> dict[str, str]:
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    argv = [
        "--repo", REPO, "--workflow", "ci.yml", "--branch", "pr",
        "--base", "master", "--head-sha", head, "--run-id", str(CURRENT_RUN),
        "--event", "pull_request", *extra,
    ]  # fmt: skip
    assert verdict.cmd_reuse_plan(argv) == 0
    fields = dict(line.split("=", 1) for line in out.read_text().splitlines())
    return mapping(json.loads(fields["reused"]))


def test_reuse_asks_the_nx_that_gates_the_checks() -> None:
    """The stand-in above is only honest while the real answer agrees with it."""
    reached = verdict._affected_tasks(["apps/api/app/main.py"])
    assert "ci:ruff" in reached
    assert "ci:biome" not in reached


def test_a_lane_whose_scope_did_not_change_since_its_pass_is_reused(
    reuse_pr: _Pr, api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    head = _push(reuse_pr, "apps/api/x.py", "py only")
    _stub_runs(api, [(7, reuse_pr.head, "master", reuse_pr.base, PASSED)])

    reused = _plan(reuse_pr, monkeypatch, tmp_path, head)

    # The TS lane read nothing that changed; the Python lane did.
    assert list(reused) == ["biome"]
    assert "run 7" in reused["biome"]


def test_the_plan_records_the_base_it_validated(
    reuse_pr: _Pr,
    api: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # The next run can only diff base movement if this one says which base it merged.
    head = _push(reuse_pr, "docs/a.md", "x")
    _stub_runs(api, [])

    _plan(reuse_pr, monkeypatch, tmp_path, head)

    master = _git(reuse_pr.repo, "rev-parse", "master")
    assert f"::notice title={verdict.VALIDATED_BASE_TITLE}::{master}" in capsys.readouterr().out


def test_base_movement_in_a_lane_scope_reruns_it(
    reuse_pr: _Pr, api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The run validates head MERGED with base: a TS commit landing on master
    # changes what biome would check, though the PR head touched only docs.
    head = _push(reuse_pr, "docs/a.md", "x", base_change=("apps/web/b.ts", "new on master"))
    _stub_runs(api, [(7, reuse_pr.head, "master", reuse_pr.base, PASSED)])

    reused = _plan(reuse_pr, monkeypatch, tmp_path, head)

    assert list(reused) == ["ruff"]


def test_base_movement_outside_a_lane_scope_keeps_it_reused(
    reuse_pr: _Pr, api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    head = _push(reuse_pr, "docs/a.md", "x", base_change=("docs/b.md", "new on master"))
    _stub_runs(api, [(7, reuse_pr.head, "master", reuse_pr.base, PASSED)])

    assert sorted(_plan(reuse_pr, monkeypatch, tmp_path, head)) == ["biome", "ruff"]


def test_a_run_that_recorded_no_base_is_not_an_anchor(
    reuse_pr: _Pr, api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Every run before the base was recorded: without it, base movement is unknowable.
    head = _push(reuse_pr, "docs/a.md", "x")
    _stub_runs(api, [(7, reuse_pr.head, "master", None, PASSED)])

    assert _plan(reuse_pr, monkeypatch, tmp_path, head) == {}


def test_a_ci_or_tooling_change_reuses_nothing(
    reuse_pr: _Pr, api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    head = _push(reuse_pr, ".github/workflows/ci.yml", "jobs: {}\n")
    _stub_runs(api, [(7, reuse_pr.head, "master", reuse_pr.base, PASSED)])

    assert _plan(reuse_pr, monkeypatch, tmp_path, head) == {}


def test_a_failed_lane_is_never_carried_forward(
    reuse_pr: _Pr, api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    head = _push(reuse_pr, "docs/a.md", "x")
    _stub_runs(
        api,
        [
            (
                7,
                reuse_pr.head,
                "master",
                reuse_pr.base,
                {"biome": "failed", "ruff": "skipped"},
            )
        ],
    )

    # Neither a failure nor a skip is a pass to reuse, however little changed.
    assert _plan(reuse_pr, monkeypatch, tmp_path, head) == {}


def test_the_anchor_is_the_newest_pass_not_the_newest_run(
    reuse_pr: _Pr, api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    failed_at = _push(reuse_pr, "apps/web/b.ts", "broke biome")
    head = _push(reuse_pr, "apps/web/b.ts", "fixed biome")
    _stub_runs(
        api,
        [
            (8, failed_at, "master", reuse_pr.base, {"biome": "failed", "ruff": "passed"}),
            (7, reuse_pr.head, "master", reuse_pr.base, PASSED),
        ],
    )  # fmt: skip

    reused = _plan(reuse_pr, monkeypatch, tmp_path, head)

    # Biome's last pass predates two TS edits, so it runs; ruff passed
    # at run 8 and nothing Python changed after it.
    assert list(reused) == ["ruff"]
    assert "run 8" in reused["ruff"]


def test_a_pass_against_another_base_is_not_reused(
    reuse_pr: _Pr, api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    head = _push(reuse_pr, "docs/a.md", "x")
    _stub_runs(api, [(7, reuse_pr.head, "feature/parent", reuse_pr.base, PASSED)])

    # A retarget changes what every lane diffs against, with no file changing.
    assert _plan(reuse_pr, monkeypatch, tmp_path, head) == {}


@pytest.mark.parametrize("head_repository", [{"full_name": "fork/gaia"}, None])
def test_a_pass_from_another_repository_is_not_reused(
    reuse_pr: _Pr,
    api: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    head_repository: dict[str, str] | None,
) -> None:
    head = _push(reuse_pr, "docs/a.md", "x")
    _stub_runs(api, [(7, reuse_pr.head, "master", reuse_pr.base, PASSED)], head_repository)

    assert _plan(reuse_pr, monkeypatch, tmp_path, head) == {}


def test_an_anchor_missing_from_the_checkout_reuses_nothing(
    reuse_pr: _Pr, api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    head = _push(reuse_pr, "docs/a.md", "x")
    _stub_runs(api, [(7, "0" * 40, "master", reuse_pr.base, PASSED)])

    # A force-push orphans the old head; without a diff there is no proof.
    assert _plan(reuse_pr, monkeypatch, tmp_path, head) == {}


def test_a_checkout_that_is_not_the_pr_merge_reuses_nothing(
    reuse_pr: _Pr, api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    head = _push(reuse_pr, "docs/a.md", "x")
    _git(reuse_pr.repo, "checkout", "-q", "pr")
    _stub_runs(api, [(7, reuse_pr.head, "master", reuse_pr.base, PASSED)])

    # With no merge commit there is no validated base to compare against.
    assert _plan(reuse_pr, monkeypatch, tmp_path, head) == {}


def test_a_manual_rerun_reuses_nothing(
    reuse_pr: _Pr, api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    head = _push(reuse_pr, "docs/a.md", "x")
    _stub_runs(api, [(7, reuse_pr.head, "master", reuse_pr.base, PASSED)])

    assert _plan(reuse_pr, monkeypatch, tmp_path, head, "--run-attempt", "2") == {}


def test_an_unreadable_api_reuses_nothing(
    reuse_pr: _Pr,
    api: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    head = _push(reuse_pr, "docs/a.md", "x")
    api.on("GET", r".", Reply(503, {"message": "unavailable"}))

    assert _plan(reuse_pr, monkeypatch, tmp_path, head) == {}
    assert "earlier runs are unreadable" in capsys.readouterr().out


def test_a_reused_pass_is_itself_an_anchor(
    reuse_pr: _Pr, api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Run 8 reused biome from run 7; nothing TS changed since, so run 8's
    # record says "reused", which carries the proof forward rather than ending the chain.
    head = _push(reuse_pr, "apps/api/x.py", "py only")
    _stub_runs(api, [(8, reuse_pr.head, "master", reuse_pr.base, {"biome": "reused — run 7"})])

    assert list(_plan(reuse_pr, monkeypatch, tmp_path, head)) == ["biome"]


def test_an_unreadable_record_reuses_nothing(
    reuse_pr: _Pr,
    api: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    head = _push(reuse_pr, "docs/a.md", "x")
    _stub_runs(api, [(7, reuse_pr.head, "master", reuse_pr.base, PASSED)])
    api.on("GET", r"/actions/artifacts/\d+/zip$", Reply(body=b"not a zip"))

    assert _plan(reuse_pr, monkeypatch, tmp_path, head) == {}
    assert "is unreadable" in capsys.readouterr().out


def test_an_expired_record_is_no_proof(
    reuse_pr: _Pr, api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    head = _push(reuse_pr, "docs/a.md", "x")
    _stub_runs(api, [(7, reuse_pr.head, "master", reuse_pr.base, PASSED)])
    expired = [{"id": 71, "name": f"{verdict.CHECKS_ARTIFACT_PREFIX}lint", "expired": True}]
    api.on("GET", r"/actions/runs/7/artifacts$", Reply(body={"artifacts": expired}))

    assert _plan(reuse_pr, monkeypatch, tmp_path, head) == {}


def test_a_check_that_opts_out_of_reuse_or_no_nx_task_decides_always_runs(
    reuse_pr: _Pr, api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # knip is reuse: false and semgrep is an action nx cannot diff; both passed and nothing changed.
    head = _push(reuse_pr, "docs/a.md", "x")
    _stub_runs(
        api,
        [
            (
                7,
                reuse_pr.head,
                "master",
                reuse_pr.base,
                {**PASSED, "knip": "passed", "semgrep": "passed"},
            )
        ],
    )

    assert sorted(_plan(reuse_pr, monkeypatch, tmp_path, head)) == ["biome", "ruff"]


# --- passed-jobs --------------------------------------------------------------
# A manual run does not start a job its branch's earlier manual run passed, unless
# something the job reads changed since. No proof of that means the job runs.

MANUAL_CHECKS = {
    c.task: c
    for c in [
        replace(REUSE_CHECKS["ci:biome"], job="lint-node"),
        replace(REUSE_CHECKS["api:test"], job="test-python"),
        replace(REUSE_CHECKS["ci:knip"], job="scan"),
    ]
}
GREEN = {
    "lint-node": "success",
    "test-python (unit-a)": "success",
    "test-python (unit-b)": "success",
    "scan": "success",
}


def _manual_runs(
    api: FakeGitHub, *runs: tuple[int, str, str | None, Mapping[str, str | None]]
) -> None:
    """Serve the branch's manual runs, newest first: (id, head sha, base tip, {job row: conclusion})."""
    listing = [{"id": n, "status": "completed", "head_sha": sha} for n, sha, _, _ in runs]
    rows = {
        str(n): [
            {
                "name": "detect",
                "conclusion": "success",
                "check_run_url": f"https://api.github.com/repos/{REPO}/check-runs/{n}0",
            },
            *({"name": name, "conclusion": conclusion} for name, conclusion in jobs.items()),
        ]
        for n, _, _, jobs in runs
    }
    title = f"{verdict.VALIDATED_BASE_TITLE} master"
    notes = {f"{n}0": [{"title": title, "message": tip}] for n, _, tip, _ in runs if tip}
    api.on(
        "GET",
        r"/actions/workflows/ci\.yml/runs$",
        Reply(body={"workflow_runs": listing}),
        query={"event": "workflow_dispatch", "branch": "pr"},
    )
    api.on(
        "GET",
        r"/actions/runs/\d+/jobs$",
        responder=lambda req: Reply(body={"jobs": rows[req.path.split("/")[-2]]}),
    )
    api.on(
        "GET",
        r"/check-runs/\d+/annotations$",
        responder=lambda req: Reply(body=notes.get(req.path.split("/")[-2], [])),
    )


def _passed_jobs(
    pr: _Pr, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *extra: str
) -> list[str]:
    def nx(changed: list[str]) -> dict[str, list[dict[str, str]]]:
        reached = {".ts": "ci:biome", ".py": "api:test"}
        return {
            reached[Path(path).suffix]: [{"kind": "input-file", "file": path}]
            for path in changed
            if Path(path).suffix in reached
        }

    monkeypatch.setattr(verdict, "_affected_tasks", nx)
    monkeypatch.setattr(nx_affected, "checks", lambda: MANUAL_CHECKS)
    _git(pr.repo, "update-ref", "refs/remotes/origin/master", "master")
    _git(pr.repo, "checkout", "-q", "pr")
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    argv = ["--repo", REPO, "--workflow", "ci.yml", "--branch", "pr", "--base", "master"]
    assert verdict.cmd_passed_jobs([*argv, "--run-id", str(CURRENT_RUN), *extra]) == 0
    jobs: list[str] = json.loads(out.read_text().removeprefix("passed_jobs="))
    return jobs


def test_a_job_that_passed_and_reads_nothing_changed_is_not_started_again(
    reuse_pr: _Pr, api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _push(reuse_pr, "apps/api/x.py", "a fix")
    _manual_runs(api, (7, reuse_pr.head, reuse_pr.base, GREEN))

    # The fix reaches test-python; scan holds an audit, which a new advisory breaks on its own.
    assert _passed_jobs(reuse_pr, monkeypatch, tmp_path) == ["lint-node"]


@pytest.mark.parametrize(
    "rows",
    [
        pytest.param({**GREEN, "test-python (unit-b)": "failure"}, id="one-slice-failed"),
        pytest.param({**GREEN, "test-python (unit-b)": "cancelled"}, id="one-slice-cancelled"),
        pytest.param({**GREEN, "test-python (unit-b)": None}, id="one-slice-never-ended"),
        pytest.param({"lint-node": "success", "test-python": "skipped"}, id="never-ran"),
    ],
)
def test_a_job_runs_again_unless_every_row_of_it_passed(
    rows: dict[str, str | None],
    reuse_pr: _Pr,
    api: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _push(reuse_pr, "docs/a.md", "x")
    _manual_runs(api, (7, reuse_pr.head, reuse_pr.base, rows))

    assert _passed_jobs(reuse_pr, monkeypatch, tmp_path) == ["lint-node"]


def test_the_newest_run_a_job_ended_in_decides(
    reuse_pr: _Pr, api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A job skipped as passed by the run between still counts; one that failed there does not."""
    _push(reuse_pr, "docs/a.md", "x")
    newer = {"lint-node": "skipped", "test-python (unit-a)": "failure"}
    _manual_runs(
        api,
        (8, reuse_pr.head, reuse_pr.base, newer),
        (7, reuse_pr.head, reuse_pr.base, GREEN),
    )

    assert _passed_jobs(reuse_pr, monkeypatch, tmp_path) == ["lint-node"]


@pytest.mark.parametrize("why", ["no base recorded", "a manual re-run", "github unreadable"])
def test_without_proof_every_job_runs(
    why: str, reuse_pr: _Pr, api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _push(reuse_pr, "docs/a.md", "x")
    recorded = None if why == "no base recorded" else reuse_pr.base
    _manual_runs(api, (7, reuse_pr.head, recorded, GREEN))
    if why == "github unreadable":
        api.on("GET", r"/actions/runs/\d+/jobs$", Reply(503, {"message": "unavailable"}))
    extra = ["--run-attempt", "2"] if why == "a manual re-run" else []

    assert _passed_jobs(reuse_pr, monkeypatch, tmp_path, *extra) == []


def test_master_moving_under_a_job_starts_it_again(
    reuse_pr: _Pr, api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _git(reuse_pr.repo, "checkout", "-q", "master")
    _commit(reuse_pr.repo, "apps/web/b.ts", "new on master")
    _git(reuse_pr.repo, "checkout", "-q", "pr")
    _git(reuse_pr.repo, "merge", "-q", "--no-edit", "master")
    _manual_runs(api, (7, reuse_pr.head, reuse_pr.base, GREEN))

    assert _passed_jobs(reuse_pr, monkeypatch, tmp_path) == ["test-python"]


# --- queue-verified -----------------------------------------------------------
# A master push whose SHA a queue run's gate already passed skips the lanes.
# Anything short of proof of that gate means the full tier.

MASTER_SHA = "a" * 40
MASTER_TREE = "e" * 40
QUEUE_RUNS = r"/actions/workflows/ci\.yml/runs$"
QUEUE_JOBS = r"/actions/runs/\d+/jobs$"
MASTER_COMMIT = rf"/git/commits/{MASTER_SHA}$"


def _gate(conclusion: str | None) -> Reply:
    """Reply with a queue run's jobs: its gate, and one job the gate does not wait for."""
    jobs = [
        {"name": "test-python (browser)", "conclusion": None},
        {"name": "quality-gate", "conclusion": conclusion},
    ]
    return Reply(body={"jobs": jobs})


def _queue_run(**overrides: Any) -> dict[str, Any]:
    run: dict[str, Any] = {
        "id": 41,
        "event": "merge_group",
        "head_sha": MASTER_SHA,
        "status": "completed",
        "conclusion": "success",
        "head_repository": {"full_name": REPO},
        "html_url": f"https://github.com/{REPO}/actions/runs/41",
    }
    run.update(overrides)
    return run


def _verified(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, str]:
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    argv = ["--repo", REPO, "--workflow", "ci.yml", "--sha", MASTER_SHA]
    assert verdict.cmd_queue_verified(argv) == 0
    return dict(line.split("=", 1) for line in out.read_text().splitlines())


def test_a_sha_a_green_merge_group_run_checked_is_verified(
    api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    api.on("GET", QUEUE_RUNS, Reply(body={"workflow_runs": [_queue_run()]}))

    fields = _verified(monkeypatch, tmp_path)

    assert fields == {
        "queue_run": "41",
        "queue_run_url": f"https://github.com/{REPO}/actions/runs/41",
    }
    (asked,) = api.requests
    assert asked.query["head_sha"] == MASTER_SHA
    # No event filter: a gitea-mq batch is a push run, and must be found too.
    assert "event" not in asked.query


@pytest.mark.parametrize(
    "run",
    [
        pytest.param({"status": "in_progress", "conclusion": None}, id="a-job-still-running"),
        pytest.param({"conclusion": "failure"}, id="an-advisory-job-failed"),
    ],
)
def test_a_queue_run_whose_gate_passed_is_verified_whatever_its_other_jobs_do(
    run: dict[str, Any], api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Run 51412384146: the queue merged with one browser job running, and master ran every check again."""
    api.on("GET", QUEUE_JOBS, _gate("success"))
    api.on("GET", QUEUE_RUNS, Reply(body={"workflow_runs": [_queue_run(**run)]}))

    assert _verified(monkeypatch, tmp_path)["queue_run"] == "41"


def test_a_sha_a_green_gitea_mq_batch_run_checked_is_verified(
    api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    batch = _queue_run(id=42, event="push", head_branch="gitea-mq/batch/7")
    api.on("GET", QUEUE_RUNS, Reply(body={"workflow_runs": [batch]}))

    assert _verified(monkeypatch, tmp_path)["queue_run"] == "42"


@pytest.mark.parametrize(
    "runs",
    [
        pytest.param([], id="no-queue-run"),
        pytest.param([_queue_run(conclusion="failure")], id="failed-run"),
        pytest.param([_queue_run(conclusion="cancelled")], id="cancelled-run"),
        pytest.param([_queue_run(status="in_progress", conclusion=None)], id="gate-not-passed-yet"),
        pytest.param([_queue_run(head_sha="b" * 40)], id="other-sha"),
        pytest.param([_queue_run(event="push")], id="not-a-merge-group"),
        pytest.param([_queue_run(event="push", head_branch="feat/x")], id="push-off-the-queue"),
        pytest.param([_queue_run(event="push", head_branch="master")], id="the-master-push-itself"),
        pytest.param([_queue_run(head_repository={"full_name": "fork/gaia"})], id="other-repo"),
        pytest.param([_queue_run(head_repository=None)], id="no-head-repo"),
    ],
)
def test_anything_but_a_green_queue_run_for_this_sha_is_the_full_tier(
    runs: list[dict[str, Any]],
    api: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # The query parameters are a filter, not a guarantee: each run is re-checked.
    api.on("GET", QUEUE_RUNS, Reply(body={"workflow_runs": runs}))
    api.on("GET", QUEUE_JOBS, _gate(None))
    api.on("GET", MASTER_COMMIT, Reply(body={"tree": {"sha": MASTER_TREE}}))

    assert _verified(monkeypatch, tmp_path) == {"queue_run": "", "queue_run_url": ""}
    assert "::warning::" not in capsys.readouterr().out


def _squash_landed(api: FakeGitHub, *batch_runs: dict[str, Any]) -> None:
    """Master's commit is a new squash commit: no run has its SHA, only its tree."""
    api.on("GET", QUEUE_RUNS, Reply(body={"workflow_runs": []}))
    api.on(
        "GET", QUEUE_RUNS, Reply(body={"workflow_runs": list(batch_runs)}), query={"event": "push"}
    )
    api.on("GET", MASTER_COMMIT, Reply(body={"tree": {"sha": MASTER_TREE}}))


def _batch_run(**overrides: Any) -> dict[str, Any]:
    batch: dict[str, Any] = {
        "id": 43,
        "event": "push",
        "head_branch": "gitea-mq/batch/9",
        "head_sha": "c" * 40,
        "head_commit": {"id": "c" * 40, "tree_id": MASTER_TREE},
    }
    return _queue_run(**{**batch, **overrides})


def test_a_squash_landing_whose_tree_a_green_batch_tested_is_verified(
    api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _squash_landed(api, _batch_run())

    assert _verified(monkeypatch, tmp_path)["queue_run"] == "43"


def test_a_squash_landing_is_verified_while_its_batch_still_runs_a_job_past_the_gate(
    api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _squash_landed(api, _batch_run(status="in_progress", conclusion=None))
    api.on("GET", QUEUE_JOBS, _gate("success"))

    assert _verified(monkeypatch, tmp_path)["queue_run"] == "43"


@pytest.mark.parametrize(
    "run",
    [
        pytest.param(_batch_run(head_commit={"tree_id": "f" * 40}), id="other-tree"),
        pytest.param(_batch_run(head_branch="feat/x"), id="same-tree-off-the-queue"),
        pytest.param(_batch_run(head_branch="master"), id="same-tree-on-master"),
        pytest.param(_batch_run(conclusion="failure"), id="same-tree-failed-batch"),
        pytest.param(
            _batch_run(head_repository={"full_name": "fork/gaia"}), id="same-tree-other-repo"
        ),
        pytest.param(_batch_run(head_commit=None), id="no-head-commit"),
    ],
)
def test_a_squash_landing_without_a_green_batch_of_its_tree_is_the_full_tier(
    run: dict[str, Any], api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _squash_landed(api, run)
    api.on("GET", QUEUE_JOBS, _gate("failure"))

    assert _verified(monkeypatch, tmp_path) == {"queue_run": "", "queue_run_url": ""}


def test_an_unreadable_commit_is_the_full_tier_never_verified(
    api: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _squash_landed(api, _batch_run())
    api.on("GET", MASTER_COMMIT, Reply(body={"tree": None}))

    assert _verified(monkeypatch, tmp_path) == {"queue_run": "", "queue_run_url": ""}
    assert "::warning::" in capsys.readouterr().out


def test_an_unreadable_run_listing_is_the_full_tier_never_verified(
    api: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    api.on("GET", QUEUE_RUNS, Reply(503, {"message": "unavailable"}))

    assert _verified(monkeypatch, tmp_path) == {"queue_run": "", "queue_run_url": ""}
    assert "::warning::" in capsys.readouterr().out
