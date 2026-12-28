"""Every gated lane reports through the verdict contract, and the gate reads it.

A lane's verdict used to be the last hundred lines of a 20k-190k line log, and
whether it produced an `::error file=,line=` annotation at all was per-lane
folklore: `python-static` did, `test-python` and `regression-proof` did not.
The contract (scripts/ci/verdict.py) fixes that only for as long as every gated
job actually goes through it — and a job can stop doing so by deleting four
lines of YAML, which is invisible in review and produces no failure anywhere.

So: every job the gate NEEDS uploads its verdicts, and the gate expects exactly
that set. A lane can then only go quiet by editing
this list, which a reviewer sees.
"""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from doc_shape import job_steps, mapping
from lib import nx_affected
import pytest
import verdict
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = {"ci.yml": REPO_ROOT / ".github" / "workflows" / "ci.yml"}
UPLOAD_VERDICT = "./.github/actions/upload-verdict"
# A lane that cannot run a local composite at all — no checkout, or a checkout
# pinned to another revision. It is declared, never silently dropped: the gate
# still fails on its job result, it just has no verdict artifact to wait for.
RESULT_ONLY = "result-only"


@pytest.fixture(scope="module", params=sorted(WORKFLOWS))
def workflow(request: pytest.FixtureRequest) -> dict[str, Any]:
    return mapping(yaml.safe_load(WORKFLOWS[request.param].read_text()))


def _gate(workflow: dict[str, Any]) -> dict[str, Any]:
    return mapping(workflow["jobs"]["quality-gate"])


def _gated_jobs(workflow: dict[str, Any]) -> list[str]:
    # A reusable-workflow caller (`uses:`) has no steps of its own to add one
    # to; nothing in the gate's needs is one today, and this keeps the
    # failure message about the real case if one ever is.
    return [j for j in _gate(workflow)["needs"] if "steps" in workflow["jobs"][j]]


def _job_name(entry: str) -> str:
    """Return the `needs` entry one `--expect` entry enforces.

    `<job>[@<family>][*<planned members>][=<result>]` — everything after the job
    name says how it is satisfied, not which job it is.
    """
    return entry.partition("=")[0].partition("*")[0].partition("@")[0].strip()


def _result_only(workflow: dict[str, Any]) -> set[str]:
    return {
        _job_name(entry) for entry in _expect_arg(workflow).split(",") if f"@{RESULT_ONLY}" in entry
    }


def _reporting_jobs(workflow: dict[str, Any]) -> list[str]:
    declared = _result_only(workflow)
    return [j for j in _gated_jobs(workflow) if j not in declared]


def _expect_arg(workflow: dict[str, Any]) -> str:
    for step in _gate(workflow)["steps"]:
        env = step.get("env", {})
        if "EXPECT" in env:
            return str(env["EXPECT"])
    raise AssertionError("the quality-gate job passes no EXPECT to `verdict.py consolidate`")


def _is_partial(step: dict[str, Any]) -> bool:
    return str(step.get("with", {}).get("partial", "")) == "true"


def test_every_gated_job_uploads_its_verdict(workflow: dict[str, Any]) -> None:
    for name in _reporting_jobs(workflow):
        steps = [s for s in job_steps(workflow["jobs"][name]) if s.get("uses") == UPLOAD_VERDICT]
        assert steps, (
            f"job '{name}' is in quality-gate.needs but never runs {UPLOAD_VERDICT} — "
            "its verdict cannot reach the gate, and the gate will read it as NO VERDICT"
        )


def test_the_upload_runs_even_when_the_lane_failed(workflow: dict[str, Any]) -> None:
    # The whole point is the red lane. Without always() the upload is skipped
    # exactly when its findings matter.
    for name in _reporting_jobs(workflow):
        for step in job_steps(workflow["jobs"][name]):
            if step.get("uses") == UPLOAD_VERDICT:
                assert "always()" in str(step.get("if", "")), (
                    f"job '{name}': the verdict upload must be `if: always()` — "
                    "a failed lane is the one whose verdict is worth reading"
                )


def test_verdict_artifact_names_are_unique(workflow: dict[str, Any]) -> None:
    # upload-artifact refuses a duplicate name, so a matrix job that does not
    # fold its matrix value into the name fails its own upload — after the
    # lane has already passed, where nobody looks.
    names: list[str] = []
    seen_steps: list[object] = []
    for name in _reporting_jobs(workflow):
        job = workflow["jobs"][name]
        # Jobs running one aliased steps list (test-python, test-python-engines)
        # are one lane over disjoint matrices: their names are one template.
        if any(job["steps"] is steps for steps in seen_steps):
            continue
        seen_steps.append(job["steps"])
        for step in job["steps"]:
            if step.get("uses") != UPLOAD_VERDICT or _is_partial(step):
                continue
            given = str(step["with"]["name"])
            if "strategy" in job:
                assert "matrix." in given or "strategy.job-index" in given, (
                    f"job '{name}' is a matrix job: its verdict artifact name {given!r} "
                    "must include the matrix value or the shards collide"
                )
            names.append(given)
    assert len(names) == len(set(names)), f"duplicate verdict artifact names: {names}"


def test_the_gate_consolidates_instead_of_printing_results(workflow: dict[str, Any]) -> None:
    runs = " ".join(str(s.get("run", "")) for s in _gate(workflow)["steps"])
    assert "verdict.py consolidate" in runs, (
        "the quality gate must reach its verdict through `verdict.py consolidate` — "
        "a hand-rolled result loop cannot tell a timeout from a failure, and sees "
        "nothing a lane actually found"
    )


def test_the_gate_expects_exactly_the_lanes_it_needs(workflow: dict[str, Any]) -> None:
    # `<job>@<family>` — the job name is what has to match `needs`; the family
    # is which lane ids satisfy it (see `verdict.py consolidate --help`).
    expected = {_job_name(entry) for entry in _expect_arg(workflow).split(",")}
    expected.discard("")
    assert expected == set(_gate(workflow)["needs"]), (
        "quality-gate's --expect list and its needs list have drifted; a lane missing "
        "from --expect can stop reporting without the gate noticing"
    )


def test_the_gate_passes_each_lanes_job_result(workflow: dict[str, Any]) -> None:
    # Without the result, consolidate cannot tell the two silences apart: a
    # SKIPPED lane legitimately writes no verdict (the changes job proved its
    # language untouched), while a successful lane that wrote none has lost its
    # reporting. Conflating them either reds every TS-only PR or hides the bug
    # this whole contract exists to catch.
    for entry in _expect_arg(workflow).split(","):
        result = entry.strip().partition("=")[2]
        lane = _job_name(entry)
        if not lane:
            continue
        assert re.fullmatch(r"\$\{\{\s*needs\." + re.escape(lane) + r"\.result\s*\}\}", result), (
            f"lane '{lane}' in --expect carries {result!r}, not its needs.<job>.result"
        )


def test_a_reporting_job_can_actually_reach_the_composite(workflow: dict[str, Any]) -> None:
    # The composite is a path in the checked-out tree. A job with no checkout,
    # or one pinned to another revision, cannot see it. Such a job must be
    # declared result-only rather than handed a step that cannot run.
    for name in _reporting_jobs(workflow):
        steps = job_steps(workflow["jobs"][name])
        checkouts = [s for s in steps if "actions/checkout" in str(s.get("uses", ""))]
        assert checkouts, (
            f"job '{name}' has no checkout, so it cannot run {UPLOAD_VERDICT}. "
            f"Declare it `{name}@{RESULT_ONLY}=...` in the gate's EXPECT instead."
        )
        assert not any((c.get("with") or {}).get("ref") for c in checkouts), (
            f"job '{name}' pins its checkout to another revision, so a composite this "
            f"branch adds does not exist in its tree. Declare it `{name}@{RESULT_ONLY}=...`."
        )


def test_a_result_only_lane_still_fails_the_gate_on_its_job_result(
    workflow: dict[str, Any],
) -> None:
    # Result-only means "no verdict expected", never "not enforced". The job
    # result still travels, so `verdict.py consolidate` can still red the gate.
    for entry in _expect_arg(workflow).split(","):
        if f"@{RESULT_ONLY}" not in entry:
            continue
        assert "=" in entry, f"result-only entry {entry!r} carries no job result — it is unenforced"


def test_every_upload_passes_the_calling_jobs_status(workflow: dict[str, Any]) -> None:
    # `job.status` can only be read by the CALLER. Inside a composite,
    # success()/failure()/cancelled() evaluate that action's own prior steps, so
    # the composite cannot work out whether its job failed — it always looked
    # successful. Run 34584038269's mutation shard 5/6 failed in
    # `setup-python-test-env` and uploaded {"status": "pass"} because of it, and
    # a false pass is the one outcome this whole contract exists to prevent.
    for name, job in workflow["jobs"].items():
        for step in job_steps(job):
            if step.get("uses") != UPLOAD_VERDICT:
                continue
            given = str(step.get("with", {}).get("status", ""))
            assert given.replace(" ", "") == "${{job.status}}", (
                f"job '{name}' calls {UPLOAD_VERDICT} with status={given!r}. It must pass "
                "`${{ job.status }}` — the composite cannot see the job's status itself, "
                "and without it every lane reports `pass`."
            )


# The checkout is never the verdict directory: a self-hosted workspace persists
# between jobs, so verdicts left in the tree get uploaded by the NEXT job to
# land on that runner, and anything else in the job that writes there rides
# along. `runner.temp` is per-job and GitHub wipes it.
CHECKOUT_DIR = "verify-logs/verdicts"


def test_the_gate_reads_verdicts_from_the_runners_own_temp_dir(workflow: dict[str, Any]) -> None:
    steps = job_steps(_gate(workflow))
    download = [s for s in steps if "download-artifact" in str(s.get("uses", ""))]
    assert download, "the gate downloads no verdict artifacts"
    for step in download:
        assert "runner.temp" in str(step["with"]["path"]), (
            f"the gate downloads verdicts to {step['with']['path']!r}; that must be "
            "runner.temp, the same per-job dir every lane uploaded from"
        )
    consolidate = [s for s in steps if "verdict.py consolidate" in str(s.get("run", ""))]
    (step,) = consolidate
    assert CHECKOUT_DIR not in str(step["run"]), (
        "the gate consolidates the CHECKOUT's verdict tree — it would read whatever "
        "a previous job on this runner left behind"
    )


def test_no_workflow_env_block_reads_a_context_it_cannot_see(workflow: dict[str, Any]) -> None:
    # `runner` is NOT available in a workflow-level or job-level `env:` — only
    # in a step's. Putting `${{ runner.temp }}` there fails the whole run at
    # parse time, the same way `matrix` in a composite did. This is the trap
    # that decided the shape of the fix: the location is resolved in the step
    # (and in verdict.py from RUNNER_TEMP), never in a shared env block.
    blocks = [("workflow", workflow.get("env", {}))]
    blocks += [(name, job.get("env", {})) for name, job in workflow["jobs"].items()]
    for where, block in blocks:
        for key, value in block.items():
            assert "runner." not in str(value), (
                f"{where} env `{key}` reads the runner context, which is not available "
                f"there: {value!r}. Resolve it in a step, or from $RUNNER_TEMP."
            )


def test_the_mutation_family_declares_how_many_shards_were_planned(
    workflow: dict[str, Any],
) -> None:
    # A family is satisfied by its members, and how many members a matrix has is
    # known only at runtime — so without the planned count one surviving shard
    # speaks for every shard that was cancelled before it could upload. The
    # planner already emits it; `*<count>` is how it reaches the gate.
    if "test-mutation" not in _gate(workflow)["needs"]:
        return
    (entry,) = [e for e in _expect_arg(workflow).split(",") if _job_name(e) == "test-mutation"]
    members = entry.partition("=")[0].partition("*")[2]
    assert re.fullmatch(
        r"\$\{\{\s*needs\.detect\.outputs\.mutation_count\s*\}\}", members.strip()
    ), (
        f"the mutation entry in --expect declares {members!r} planned members. It must carry "
        "`*${{ needs.detect.outputs.mutation_count }}` — the shard count detect's plan packed "
        "the diff into, and the only thing that makes a missing shard visible to the gate"
    )


def test_a_fixed_matrix_declares_every_member_to_the_gate(workflow: dict[str, Any]) -> None:
    # A family is satisfied by ANY member, so a shard cancelled before its
    # upload is silently spoken for by its sibling unless the gate is told how
    # many members to expect. A fixed matrix knows that count when it is written.
    entries = {_job_name(e): e for e in _expect_arg(workflow).split(",") if e.strip()}
    fixed = 0
    for name in _gated_jobs(workflow):
        matrix = workflow["jobs"][name].get("strategy", {}).get("matrix", {})
        for values in matrix.values():
            if not isinstance(values, list):
                continue
            fixed += 1
            planned = entries[name].partition("=")[0].partition("*")[2].strip()
            assert planned == str(len(values)), (
                f"job '{name}' runs {len(values)} matrix members but the gate's --expect "
                f"entry {entries[name]!r} declares {planned or 'no'} planned members"
            )
    assert fixed, "no gated job runs a fixed matrix; drop this test with the last one"


def test_the_mutation_shard_declares_the_namespace_it_owns(workflow: dict[str, Any]) -> None:
    # mutation.py writes one verdict per MODULE under `mutation/`, not under the
    # shard's own lane, so without this the ownership check would reject every
    # one of them.
    for name, job in workflow["jobs"].items():
        for step in job_steps(job):
            if step.get("uses") != UPLOAD_VERDICT:
                continue
            lane = str(step["with"].get("lane", ""))
            if not lane.startswith("mutation/"):
                continue
            assert step["with"].get("family") == "mutation", (
                f"job '{name}' uploads lane {lane!r} but does not declare "
                "`family: mutation`, so its per-module verdicts read as foreign"
            )


# A required check whose latest run is `skipped` counts as PASSING, so the gate
# may never skip: with detect failed every lane skips, and a gate that
# skipped with them would publish green. And no step may special-case a PR
# edit: ci.yml does not run on `edited` at all (a retarget re-runs it from
# pr-title.yml), so an edit guard here would be dead code.


def test_the_gate_never_skips_and_never_special_cases_an_edit(workflow: dict[str, Any]) -> None:
    gate = _gate(workflow)

    assert "always()" in str(gate.get("if", ""))
    for step in gate["steps"]:
        assert "edited" not in str(step.get("if", "")), step


# ---------------------------------------------------------------------------
# Grouped jobs. Every check is an nx target whose metadata.ci names its job;
# the job runs them in one `runner.py run-job` step and `verdict.py
# post-statuses` turns each into a commit status and a verdict. A job that
# forgets either step, or a step-run check post-statuses is not told about,
# is a check that can fail in silence.
# ---------------------------------------------------------------------------

POST = "verdict.py post-statuses"


def _checks_by_job() -> dict[str, list[nx_affected.Check]]:
    jobs: dict[str, list[nx_affected.Check]] = {}
    for check in nx_affected.checks().values():
        if check.check:
            jobs.setdefault(check.job, []).append(check)
    return jobs


def _steps_running(job: dict[str, Any], command: str) -> list[dict[str, Any]]:
    return [s for s in job["steps"] if command in str(s.get("run", ""))]


def test_every_check_names_a_job_ci_yml_has(workflow: dict[str, Any]) -> None:
    for check in nx_affected.checks().values():
        assert check.job in workflow["jobs"], check.task


def test_every_grouped_job_runs_its_nx_checks_then_posts_every_check(
    workflow: dict[str, Any],
) -> None:
    grouped = _checks_by_job()
    assert grouped, "no nx target names a check"
    for name, checks in grouped.items():
        job = workflow["jobs"][name]
        steps = job["steps"]
        (post,) = _steps_running(job, f"{POST} --job {name} ")
        assert post["if"] == "always()", name
        if any(c.runner == "nx" for c in checks):
            (run,) = _steps_running(job, f"python3 scripts/ci/runner.py run-job {name}")
            assert run.get("continue-on-error") is True, (
                f"{name}: one red check must not skip the post"
            )
            assert steps.index(run) < steps.index(post), name
        for check in (c for c in checks if c.runner != "nx"):
            (step,) = [s for s in steps if s.get("id") == check.check]
            assert step.get("continue-on-error") is True, (name, check.check)
            assert steps.index(step) < steps.index(post), (name, check.check)
            assert f"--step {check.check}=${{{{ steps.{check.check}.outcome }}}}" in post["run"], (
                f"{name}: post-statuses is never told {check.check}'s outcome"
            )


def test_every_step_that_posts_statuses_is_told_its_own_job_id(workflow: dict[str, Any]) -> None:
    """The id is the status link; `job` is unreadable in a job-level env, so each step reads it."""
    posting = [
        (name, step)
        for name, job in workflow["jobs"].items()
        for step in job_steps(job)
        if POST in str(step.get("run", "")) or "runner.py run-job" in str(step.get("run", ""))
    ]
    assert posting, "found no step that posts statuses"
    for name, step in posting:
        env = mapping(step.get("env") or {})
        assert env.get("JOB_CHECK_RUN_ID") == "${{ job.check_run_id }}", (name, step.get("name"))
        if POST in str(step["run"]):
            assert '--job-id "$JOB_CHECK_RUN_ID"' in step["run"], (name, step.get("name"))


def test_every_check_has_an_area() -> None:
    # post-statuses posts `ci / <area> / <check>`; an area-less check has no status.
    for checks in _checks_by_job().values():
        for check in checks:
            assert check.area in {"node", "python", "contracts", "tests", "security", "build"}, (
                check.task
            )


def test_a_check_name_belongs_to_one_job() -> None:
    # Two jobs posting one status context overwrite each other.
    owner: dict[str, str] = {}
    for name, checks in _checks_by_job().items():
        for check in checks:
            assert owner.setdefault(str(check.check), name) == name, check.task


def test_a_partial_upload_runs_only_when_a_failing_verdict_is_waiting(
    workflow: dict[str, Any],
) -> None:
    pending = f"env.{verdict.PENDING_UPLOAD_ENV} == '1'"
    partials = 0
    for name, job in workflow["jobs"].items():
        for step in job_steps(job):
            if step.get("uses") == UPLOAD_VERDICT and _is_partial(step):
                partials += 1
                assert pending in str(step.get("if", "")), (name, step.get("if"))
                assert "always()" in str(step.get("if", "")), name
    assert partials, "no job uploads its verdicts mid-run"


def test_a_partial_upload_overwrites_the_jobs_own_artifact(workflow: dict[str, Any]) -> None:
    # Two names would put one lane in front of the gate twice; the composite
    # overwrites, so a partial upload must name the artifact the job ends with.
    for name in _reporting_jobs(workflow):
        job = workflow["jobs"][name]
        # Either side may spell the job as `${{ github.job }}`; compare resolved names.
        names = [
            (_is_partial(s), str(s["with"]["name"]).replace("${{ github.job }}", name))
            for s in job["steps"]
            if s.get("uses") == UPLOAD_VERDICT
        ]
        finals = {artifact for partial, artifact in names if not partial}
        for given in (artifact for partial, artifact in names if partial):
            assert given in finals, f"{name}: partial upload {given!r} is not one of {finals}"


@pytest.mark.parametrize(
    "path", sorted((REPO_ROOT / ".github" / "workflows").glob("*.yml")), ids=lambda p: p.name
)
def test_a_steps_shell_script_resolves_from_its_working_directory(path: Path) -> None:
    """A relative verdict.py under working-directory: apps/api failed to open, and the check read as red."""
    unresolved = []
    for job_id, job in (mapping(yaml.safe_load(path.read_text())).get("jobs") or {}).items():
        default = ((job.get("defaults") or {}).get("run") or {}).get("working-directory", ".")
        for step in job_steps(job):
            script = re.match(r"python3 (\S+\.py)", str(step.get("shell", "")))
            cwd = REPO_ROOT / str(step.get("working-directory", default))
            if script and not (cwd / script.group(1)).is_file():
                unresolved.append(
                    f"{job_id}/{step.get('id') or step.get('name')}: {script.group(1)}"
                )
    assert unresolved == []


def test_every_job_that_reads_the_checks_installs_node_first(workflow: dict[str, Any]) -> None:
    """Every job calling run-job or post-statuses must load detect's NX_GRAPH_FILE or install nx first."""
    graph_providers = {"./.github/actions/task-files", "./.github/actions/setup-node-pnpm"}
    for name, job in workflow["jobs"].items():
        steps = job_steps(job)
        readers = [
            i for i, s in enumerate(steps)
            if "verdict.py post-statuses" in str(s.get("run", ""))
            or "runner.py run-job" in str(s.get("run", ""))
        ]  # fmt: skip
        if not readers:
            continue
        setups = [i for i, s in enumerate(steps) if s.get("uses") in graph_providers]
        assert setups and setups[0] < readers[0], (
            f"{name} reads nx check metadata before loading task-files (NX_GRAPH_FILE) or installing nx"
        )


# The browser slice and the Obscura build it needs are advisory (founder,
# 2026-12-20: Obscura is barely used): a red or missing one never fails a PR or
# a batch, and its findings stay readable under `advisory-verdict-*`.
ADVISORY_JOBS = ("obscura-bin", "test-python-engines")


def test_the_browser_slice_and_its_engine_build_are_outside_the_gate(
    workflow: dict[str, Any],
) -> None:
    gate = _gate(workflow)
    expected = {_job_name(entry) for entry in _expect_arg(workflow).split(",") if entry.strip()}
    for name in ADVISORY_JOBS:
        assert name in workflow["jobs"], name
        assert name not in gate["needs"], f"{name} would gate the merge"
        assert name not in expected, f"{name} is still in the gate's EXPECT"
    # coverage is gated, so needing the browser slice would gate on it through coverage.
    assert "test-python-engines" not in workflow["jobs"]["coverage"]["needs"]


def test_an_advisory_upload_lands_where_the_gate_never_reads(workflow: dict[str, Any]) -> None:
    (download,) = [
        s for s in job_steps(_gate(workflow)) if "actions/download-artifact" in str(s.get("uses"))
    ]
    pattern = download["with"]["pattern"]
    assert pattern == "verdict-*"
    composite = yaml.safe_load(
        (REPO_ROOT / ".github" / "actions" / "upload-verdict" / "action.yml").read_text()
    )
    (upload,) = [s for s in composite["runs"]["steps"] if s.get("name") == "Upload the verdict"]
    assert upload["with"]["name"].startswith("${{ inputs.advisory == 'true' && 'advisory-verdict'")
    obscura = [
        s for s in workflow["jobs"]["obscura-bin"]["steps"] if s.get("uses") == UPLOAD_VERDICT
    ]
    assert [s["with"]["advisory"] for s in obscura] == ["true"]
    shared = workflow["jobs"]["test-python-engines"]["steps"]
    for step in (s for s in shared if s.get("uses") == UPLOAD_VERDICT):
        if str(step["with"]["name"]).startswith("test-python-"):
            assert step["with"]["advisory"] == "${{ env.SLICE_ENGINES }}", step
